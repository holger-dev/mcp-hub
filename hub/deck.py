"""Nextcloud Deck über dessen REST-Schnittstelle."""
import datetime as dt
import re
from zoneinfo import ZoneInfo

import requests


class DeckError(Exception):
    pass


def due_iso(value: str, tz: str):
    """'JJJJ-MM-TT' oder 'JJJJ-MM-TTTHH:MM' in der Zeitzone des Dienstes -> ISO mit Zeitzonenangabe."""
    if not value:
        return None
    try:
        d = dt.datetime.fromisoformat(value)
    except ValueError:
        raise DeckError(f"Fälligkeit bitte als JJJJ-MM-TT oder JJJJ-MM-TTTHH:MM angeben, nicht '{value}'.") from None
    if d.tzinfo is None:
        if len(value) <= 10:
            d = d.replace(hour=23, minute=59)
        d = d.replace(tzinfo=ZoneInfo(tz))
    # Deck speichert die Uhrzeit so, wie sie in der Angabe steht, und liest sie später als UTC. Eine Angabe
    # mit +01:00 käme deshalb eine Stunde zu spät heraus. Also immer in UTC umrechnen und so senden.
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def color(value: str) -> str:
    """Farbe als sechsstelliger Hex-Wert ohne #, wie Deck sie erwartet."""
    c = (value or "").strip().lstrip("#").lower()
    if not re.fullmatch(r"[0-9a-f]{6}", c):
        raise DeckError(f"Farbe bitte als Hex-Wert wie 0082c9 angeben, nicht '{value}'.")
    return c


def parse_due(value):
    """Fälligkeit aus Deck als datetime mit Zeitzone, sonst None."""
    if not value:
        return None
    try:
        d = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def show_due(value, tz: str) -> str:
    if not value:
        return ""
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        return str(value)


def uid(user) -> str:
    if isinstance(user, dict):
        return user.get("uid") or user.get("primaryKey") or (user.get("participant") or {}).get("uid") or ""
    return user or ""


def card_summary(c: dict, tz: str, full: bool = False) -> dict:
    desc = c.get("description") or ""
    return {
        "id": c.get("id"), "titel": c.get("title", ""), "stapel_id": c.get("stackId"),
        "faellig": show_due(c.get("duedate"), tz), "erledigt": bool(c.get("done")), "archiviert": bool(c.get("archived")),
        "labels": [{"id": l.get("id"), "titel": l.get("title")} for l in c.get("labels") or []],
        "zugewiesen": [uid(a.get("participant") if isinstance(a, dict) and "participant" in a else a)
                       for a in c.get("assignedUsers") or []],
        "kommentare": c.get("commentsCount", 0), "anhaenge": c.get("attachmentCount", 0),
        "beschreibung": desc if full else desc[:300] + ("…" if len(desc) > 300 else ""),
    }


class Deck:
    def __init__(self, base_url: str, user: str, password: str):
        self.base = base_url.rstrip("/")
        self.s = requests.Session()
        self.s.auth = (user, password)
        self.s.headers.update({"OCS-APIRequest": "true", "Accept": "application/json", "User-Agent": "mcp-hub/1.0"})

    def call(self, method: str, path: str, data=None, ocs: bool = False):
        root = "/ocs/v2.php/apps/deck/api/v1.0" if ocs else "/index.php/apps/deck/api/v1.0"
        try:
            r = self.s.request(method, self.base + root + path, json=data, timeout=40)
        except requests.RequestException as e:
            raise DeckError(f"Nextcloud nicht erreichbar: {type(e).__name__}") from None
        if r.status_code == 401:
            raise DeckError("Anmeldung abgelehnt (Benutzername oder App-Passwort falsch).")
        if r.status_code == 403:
            raise DeckError("Keine Berechtigung für diese Aktion in Deck.")
        if r.status_code == 404:
            raise DeckError("Nicht gefunden. Entweder ist Deck nicht installiert oder Board, Stapel oder Karte gibt es nicht.")
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or ""
            except Exception:
                msg = ""
            raise DeckError(f"Deck meldet Status {r.status_code}. {msg}".strip())
        if not r.content:
            return None
        try:
            body = r.json()
        except ValueError:
            raise DeckError("Unlesbare Antwort von Deck.") from None
        return body["ocs"]["data"] if ocs and isinstance(body, dict) and "ocs" in body else body

    def boards(self) -> list:
        return [b for b in self.call("GET", "/boards") or [] if not b.get("deletedAt")]

    def stacks(self, board_id: int) -> list:
        return sorted(self.call("GET", f"/boards/{int(board_id)}/stacks") or [], key=lambda s: s.get("order", 0))

    def card(self, board_id, stack_id, card_id) -> dict:
        return self.call("GET", f"/boards/{int(board_id)}/stacks/{int(stack_id)}/cards/{int(card_id)}")

    def create_card(self, board_id, stack_id, title, description="", duedate=None) -> dict:
        data = {"title": title, "type": "plain", "order": 999, "description": description or ""}
        if duedate:
            data["duedate"] = duedate
        return self.call("POST", f"/boards/{int(board_id)}/stacks/{int(stack_id)}/cards", data)

    @staticmethod
    def card_data(cur: dict) -> dict:
        """Vollständiger Stand einer Karte für PUT: Deck setzt jedes weggelassene Feld zurück."""
        data = {"title": cur.get("title", ""), "description": cur.get("description") or "", "type": cur.get("type") or "plain",
                "owner": uid(cur.get("owner")), "order": cur.get("order", 999), "duedate": cur.get("duedate"),
                "archived": bool(cur.get("archived")), "done": cur.get("done")}
        if "startdate" in cur:
            data["startdate"] = cur.get("startdate")
        return data

    def put_card(self, board_id, stack_id, card_id, fields: dict) -> dict:
        """fields überschreibt die vorhandenen Werte; alles andere bleibt, wie es ist."""
        data = self.card_data(self.card(board_id, stack_id, card_id))
        data.update(fields)
        return self.call("PUT", f"/boards/{int(board_id)}/stacks/{int(stack_id)}/cards/{int(card_id)}", data)

    def transfer_card(self, board_id, stack_id, card_id, target_board_id, target_stack_id, order=0) -> bool:
        """Versucht, eine Karte in ein ANDERES Board zu verschieben, und meldet, ob es geklappt hat.
        Deck nimmt den Stapel aus der Adresse; je nach Version klappt das über das normale Ändern der Karte
        oder über reorder. Beide Wege werden probiert und danach am Ziel-Board nachgeprüft."""
        tb, ts, cid = int(target_board_id), int(target_stack_id), int(card_id)
        data = self.card_data(self.card(board_id, stack_id, card_id))
        data.update({"stackId": ts, "order": int(order)})
        for method, path, body in (("PUT", f"/boards/{tb}/stacks/{ts}/cards/{cid}", data),
                                   ("PUT", f"/boards/{tb}/stacks/{ts}/cards/{cid}/reorder", {"order": int(order), "stackId": ts})):
            try:
                self.call(method, path, body)
            except DeckError:
                pass
            if self.find_stack(tb, cid) == ts:
                return True
        return False

    def move_card(self, board_id, stack_id, card_id, target_stack_id, order=0):
        """Deck liest den Stapel aus der Adresse, nicht aus den Daten: Der ZIEL-Stapel gehört deshalb in die
        Adresse. Mit dem Quellstapel dort würde die Karte nur innerhalb ihres Stapels umsortiert."""
        self.call("PUT", f"/boards/{int(board_id)}/stacks/{int(target_stack_id)}/cards/{int(card_id)}/reorder",
                  {"order": int(order), "stackId": int(target_stack_id)})
        now = self.find_stack(board_id, card_id)
        if now != int(target_stack_id):
            raise DeckError("Deck hat die Karte nicht verschoben; sie liegt weiter im Stapel "
                            f"{now if now is not None else '?'}.")

    def find_stack(self, board_id, card_id):
        for st in self.stacks(board_id):
            if any(c.get("id") == int(card_id) for c in st.get("cards") or []):
                return st.get("id")
        return None

    def delete_card(self, board_id, stack_id, card_id):
        self.call("DELETE", f"/boards/{int(board_id)}/stacks/{int(stack_id)}/cards/{int(card_id)}")

    def card_link(self, board_id, stack_id, card_id, action: str, key: str, value):
        self.call("PUT", f"/boards/{int(board_id)}/stacks/{int(stack_id)}/cards/{int(card_id)}/{action}", {key: value})

    def comments(self, card_id) -> list:
        return self.call("GET", f"/cards/{int(card_id)}/comments", ocs=True) or []

    def comment(self, card_id, text: str):
        return self.call("POST", f"/cards/{int(card_id)}/comments", {"message": text}, ocs=True)

    def board(self, board_id) -> dict:
        return self.call("GET", f"/boards/{int(board_id)}")

    def create_board(self, title: str, color: str) -> dict:
        return self.call("POST", "/boards", {"title": title, "color": color})

    def update_board(self, board_id, fields: dict) -> dict:
        cur = self.board(board_id)
        data = {"title": cur.get("title", ""), "color": cur.get("color") or "0082c9", "archived": bool(cur.get("archived"))}
        data.update(fields)
        return self.call("PUT", f"/boards/{int(board_id)}", data)

    def create_label(self, board_id, title: str, color: str) -> dict:
        return self.call("POST", f"/boards/{int(board_id)}/labels", {"title": title, "color": color})

    def update_label(self, board_id, label_id, title: str, color: str) -> dict:
        return self.call("PUT", f"/boards/{int(board_id)}/labels/{int(label_id)}", {"title": title, "color": color})

    def create_stack(self, board_id, title: str) -> dict:
        return self.call("POST", f"/boards/{int(board_id)}/stacks", {"title": title, "order": 999})

    def upload_attachment(self, board_id, stack_id, card_id, name: str, ctype: str, data: bytes):
        """Lädt eine Datei als Anhang an die Karte hoch (Deck legt sie im Deck-Ordner der Nextcloud ab)."""
        url = self.base + f"/index.php/apps/deck/api/v1.1/boards/{int(board_id)}/stacks/{int(stack_id)}/cards/{int(card_id)}/attachments"
        try:
            r = self.s.post(url, data={"type": "file"}, files={"file": (name, data, ctype or "application/octet-stream")}, timeout=120)
        except requests.RequestException as e:
            raise DeckError(f"Nextcloud nicht erreichbar: {type(e).__name__}") from None
        if r.status_code >= 400:
            raise DeckError(f"Deck hat den Anhang abgelehnt (Status {r.status_code}).")
