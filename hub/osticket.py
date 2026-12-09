"""osTicket über das Plugin "Hub API" (Adressen unter /api/hub/) und die eingebaute Ticket-Anlage."""
import base64
import datetime as dt
from zoneinfo import ZoneInfo

import requests

from . import config


class TicketError(Exception):
    pass


_PREFIX = {}          # Basisadresse -> "/api" oder "/api/http.php" (je nach Webserver-Einstellung)


def local(iso: str, tz: str = "") -> str:
    """UTC-Zeit des Plugins -> lesbare Ortszeit."""
    if not iso:
        return ""
    try:
        t = dt.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return iso
    return t.astimezone(ZoneInfo(tz or config.DEFAULT_TZ)).strftime("%Y-%m-%d %H:%M")


class Tickets:
    def __init__(self, base_url: str, key: str):
        self.base = base_url.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"X-API-Key": key, "Accept": "application/json", "User-Agent": "mcp-hub/2"})

    def _request(self, method, path, data=None, params=None):
        prefixes = [_PREFIX[self.base]] if self.base in _PREFIX else ["/api", "/api/http.php"]
        last = None
        for pre in prefixes:
            try:
                r = self.s.request(method, self.base + pre + path, json=data, params=params, timeout=60,
                                   allow_redirects=False)
            except requests.RequestException as e:
                raise TicketError(f"osTicket nicht erreichbar: {type(e).__name__}") from None
            last = r
            # Ohne URL-Umschreibung kennt der Webserver /api/hub/... nicht: dann den langen Weg versuchen
            if r.status_code in (404, 400, 301, 302) and not _is_json(r) and len(prefixes) > 1 and pre == "/api":
                continue
            _PREFIX[self.base] = pre
            break
        return last

    def call(self, method, path, data=None, params=None):
        r = self._request(method, "/hub" + path, data, params)
        msg = ""
        if _is_json(r):
            try:
                body = r.json()
            except ValueError:
                body = None
            if r.status_code < 400:
                return body
            msg = (body or {}).get("error", "") if isinstance(body, dict) else ""
        if r.status_code == 401:
            raise TicketError("osTicket lehnt den API-Key ab. Der Key muss aktiv sein und in osTicket auf die "
                              "IP-Adresse des Hubs ausgestellt sein (Verwalten → API).")
        if r.status_code < 400 or (r.status_code in (400, 404) and not msg):
            raise TicketError("Unter dieser Adresse antwortet das Plugin 'Hub API' nicht. Ist es in osTicket "
                              "installiert, eine Instanz angelegt und aktiviert?")
        raise TicketError(msg or f"osTicket meldet Status {r.status_code}.")

    # ---- Lesen ----
    def ping(self):
        return self.call("GET", "/ping")

    def meta(self):
        return self.call("GET", "/meta")

    def tickets(self, **params):
        return self.call("GET", "/tickets", params={k: v for k, v in params.items() if v not in ("", None, 0, False)})

    def ticket(self, number):
        return self.call("GET", f"/tickets/{number}")

    def attachment(self, number, att_id):
        a = self.call("GET", f"/tickets/{number}/attachments/{int(att_id)}")
        return a["name"], a.get("type") or "application/octet-stream", base64.b64decode(a["data"])

    # ---- Schreiben ----
    @staticmethod
    def _files(files):
        return [{"name": n, "type": t, "data": base64.b64encode(d).decode()} for n, t, d in files or []]

    def reply(self, number, text, status_id=0, signature="mine", files=None):
        return self.call("POST", f"/tickets/{number}/reply", {"text": text, "status_id": status_id, "notify": True,
                                                             "signature": signature, "attachments": self._files(files)})

    def note(self, number, text, title="", status_id=0, files=None):
        return self.call("POST", f"/tickets/{number}/note", {"text": text, "title": title, "status_id": status_id,
                                                            "attachments": self._files(files)})

    def set_status(self, number, status_id, comment=""):
        return self.call("POST", f"/tickets/{number}/status", {"status_id": status_id, "comment": comment})

    def assign(self, number, staff_id, note=""):
        return self.call("POST", f"/tickets/{number}/assign", {"staff_id": staff_id, "note": note})

    def create(self, email, name, subject, message, topic_id=0):
        """Eingebaute osTicket-Schnittstelle. Der Key braucht dafür in osTicket das Recht 'Tickets erstellen'."""
        data = {"email": email, "name": name, "subject": subject, "message": message, "source": "API",
                "alert": True, "autorespond": False}
        if topic_id:
            data["topicId"] = int(topic_id)
        r = self._request("POST", "/tickets.json", data)
        if r.status_code == 201:
            return r.text.strip().strip('"')
        if r.status_code == 401:
            raise TicketError("osTicket lehnt die Anlage ab. Der API-Key braucht in osTicket das Häkchen "
                              "'Kann Tickets erstellen' und muss auf die IP-Adresse des Hubs ausgestellt sein.")
        raise TicketError(f"Ticket nicht angelegt (Status {r.status_code}): {r.text.strip()[:300]}")


def _is_json(r) -> bool:
    return "json" in (r.headers.get("Content-Type") or "").lower()
