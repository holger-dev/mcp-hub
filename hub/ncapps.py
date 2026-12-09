"""Eigene Nextcloud-Apps: School Planner (Unterrichtsplanung) und NextLedger (Buchhaltung)."""
import hashlib
import datetime as dt
import time
from zoneinfo import ZoneInfo

import requests
from http.cookiejar import DefaultCookiePolicy


class AppError(Exception):
    pass


class NcApp:
    """Gemeinsame Grundlage: Anmeldung per App-Passwort an den Schnittstellen einer Nextcloud-App."""
    app = ""
    label = ""

    def __init__(self, base_url: str, user: str, password: str):
        self.base = base_url.rstrip("/") + f"/index.php/apps/{self.app}/api"
        self.s = requests.Session()
        self.s.auth = (user, password)
        # Ohne Cookies und mit diesem Kopf akzeptiert Nextcloud die Anfrage auch ohne CSRF-Token.
        self.s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self.s.headers.update({"OCS-APIRequest": "true", "Accept": "application/json", "User-Agent": "mcp-hub/1.0"})

    def call(self, method: str, path: str, data=None, params=None, files=None, raw: bool = False):
        try:
            r = self.s.request(method, self.base + path, json=data if files is None else None, params=params,
                               files=files, timeout=90)
        except requests.RequestException as e:
            raise AppError(f"Nextcloud nicht erreichbar: {type(e).__name__}") from None
        if r.status_code == 401:
            raise AppError("Anmeldung abgelehnt (Benutzername oder App-Passwort falsch).")
        if r.status_code == 412:
            raise AppError(f"{self.label} hat die Anfrage aus Sicherheitsgründen abgewiesen (CSRF-Prüfung). "
                           "Diese Funktion ist in der App nur für die Weboberfläche freigegeben.")
        if r.status_code == 404:
            raise AppError(f"In {self.label} nicht gefunden. Ist die App installiert und stimmt die Nummer?")
        if r.status_code >= 400:
            msg = ""
            try:
                body = r.json()
                msg = body.get("message") or body.get("error") or ""
            except Exception:
                pass
            raise AppError(f"{self.label} meldet Status {r.status_code}. {msg}".strip())
        if raw:
            return r.content
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            raise AppError(f"Unlesbare Antwort von {self.label}. Stimmt die Adresse der Nextcloud?") from None


# ======================= School Planner =======================

_PLAN_CACHE = {}


class Planner(NcApp):
    app, label = "schoolplanner", "School Planner"

    def data(self, fresh: bool = False) -> dict:
        """Alle Kurse mit Stunden und Elementen. Kurz zwischengespeichert, damit eine Abfolge von Aufrufen
        nicht jedes Mal alles neu lädt."""
        key = self._key()
        hit = _PLAN_CACHE.get(key)
        if hit and not fresh and time.time() - hit[0] < 30:
            return hit[1]
        try:
            d = self.call("GET", "/bootstrap") or {}
            d["eingeschraenkt"] = False
        except AppError as e:
            if "CSRF" not in str(e):
                raise
            # Ausweichweg: die Lese-Schnittstelle für den Offline-Client (rund 400 Tage, ohne Reflexion).
            today = dt.date.today()
            d = self.call("GET", "/v1/sync", params={"from": (today - dt.timedelta(days=200)).isoformat(),
                                                     "to": (today + dt.timedelta(days=199)).isoformat()}) or {}
            d["eingeschraenkt"] = True
        _PLAN_CACHE[key] = (time.time(), d)
        return d

    def forget(self):
        _PLAN_CACHE.pop(self._key(), None)

    def _key(self) -> tuple:
        # Mit Passwort im Schlüssel: ein Treffer setzt voraus, dass dieselben Zugangsdaten schon einmal galten.
        return (self.base, self.s.auth[0], hashlib.sha256(self.s.auth[1].encode()).hexdigest())

    def publish(self, course_id: int) -> dict:
        """Erzeugt die öffentliche Kursseite neu (das macht die App nach Änderungen nicht von allein)."""
        try:
            r = self.call("POST", f"/courses/{int(course_id)}/publish") or {}
        except AppError as e:
            return {"ok": False, "fehler": str(e)}
        self.forget()
        return {"ok": True, "url": r.get("publicUrl") or ""}

    def republish(self, *course_ids) -> str:
        """Nach einer Änderung: Kursseite auffrischen, aber nur bei Kursen, die schon veröffentlicht sind."""
        notes = []
        for cid in dict.fromkeys(int(c) for c in course_ids if c):
            try:
                course = self.course(cid)
            except AppError:
                continue
            if not course.get("publishedUrl"):
                notes.append(f"{course.get('name')}: Kurs hat noch keine Kursseite, nichts veröffentlicht")
                continue
            r = self.publish(cid)
            notes.append(f"{course.get('name')}: Kursseite aktualisiert" if r["ok"] else
                         f"{course.get('name')}: Kursseite NICHT aktualisiert ({r['fehler']}). Bitte in der App veröffentlichen")
        return "; ".join(notes)

    def courses(self) -> list:
        return self.data().get("courses") or []

    def course(self, course_id: int) -> dict:
        for c in self.courses():
            if int(c.get("id", 0)) == int(course_id):
                return c
        raise AppError(f"Kurs {course_id} gibt es nicht. Vorhanden: "
                       + ", ".join(f"{c.get('id')} {c.get('name')}" for c in self.courses()))

    def lesson(self, lesson_id: int) -> tuple:
        for c in self.courses():
            for l in c.get("lessons") or []:
                if int(l.get("id", 0)) == int(lesson_id):
                    return c, l
        raise AppError(f"Stunde {lesson_id} nicht gefunden.")

    def item(self, item_id: int) -> tuple:
        for c in self.courses():
            for l in c.get("lessons") or []:
                for it in l.get("items") or []:
                    if int(it.get("id", 0)) == int(item_id):
                        return c, l, it
        raise AppError(f"Element {item_id} nicht gefunden.")

    def write(self, method, path, data=None, files=None):
        res = self.call(method, path, data, files=files)
        self.forget()
        return res


def lesson_view(course: dict, lesson: dict, full: bool = True) -> dict:
    items = sorted(lesson.get("items") or [], key=lambda i: (i.get("sortOrder", 0), i.get("id", 0)))
    out = {"id": lesson.get("id"), "kurs": course.get("name"), "kurs_id": course.get("id"),
           "datum": lesson.get("lessonDate"), "stunde": lesson.get("lessonSlot"), "titel": lesson.get("title"),
           "ziel": lesson.get("goal") or ""}
    if full:
        out.update(beschreibung=(lesson.get("description") or "")[:6000], reflexion=(lesson.get("reflection") or "")[:3000],
                   elemente=[{"id": i.get("id"), "titel": i.get("title"), "beschreibung": (i.get("description") or "")[:4000],
                              "lehrerhinweis": i.get("teacherNote") or "", "freigegeben": bool(i.get("published")),
                              "aktuell": bool(i.get("isCurrent")),
                              "anhaenge": [a.get("fileName") for a in i.get("attachments") or []]} for i in items])
    else:
        out["elemente"] = [i.get("title") for i in items]
    return out


def check_date(value: str) -> str:
    try:
        return dt.date.fromisoformat((value or "")[:10]).isoformat()
    except ValueError:
        raise AppError(f"Datum bitte als JJJJ-MM-TT angeben, nicht '{value}'.") from None


def check_slot(value) -> int:
    slot = int(value)
    if not 1 <= slot <= 8:
        raise AppError("Die Unterrichtsstunde (slot) muss zwischen 1 und 8 liegen.")
    return slot


# ======================= NextLedger =======================

class Ledger(NcApp):
    app, label = "nextledger", "NextLedger"

    def active_year(self, fiscal_year_id: int = 0) -> dict:
        years = self.call("GET", "/fiscal-years") or []
        if fiscal_year_id:
            for y in years:
                if int(y.get("id", 0)) == int(fiscal_year_id):
                    return y
            raise AppError(f"Wirtschaftsjahr {fiscal_year_id} gibt es nicht.")
        for y in years:
            if y.get("isActive"):
                return y
        raise AppError("In NextLedger ist kein Wirtschaftsjahr aktiv.")

    def tax(self) -> tuple:
        t = self.call("GET", "/settings/tax") or {}
        return int(t.get("vatRateBp") or 0), bool(t.get("isSmallBusiness"))


def eur(cents) -> float:
    return round((cents or 0) / 100, 2)


def cents(amount) -> int:
    return int(round(float(amount) * 100))


def stamp(date: str, tz: str) -> int:
    """Datum JJJJ-MM-TT als Zeitstempel zur Mittagszeit, damit keine Zeitzone den Tag verschiebt."""
    try:
        d = dt.date.fromisoformat((date or "")[:10])
    except ValueError:
        raise AppError(f"Datum bitte als JJJJ-MM-TT angeben, nicht '{date}'.") from None
    return int(dt.datetime(d.year, d.month, d.day, 12, 0, tzinfo=ZoneInfo(tz)).timestamp())


def day(ts, tz: str) -> str:
    if not ts:
        return ""
    try:
        return dt.datetime.fromtimestamp(int(ts), ZoneInfo(tz)).date().isoformat()
    except (ValueError, OSError, TypeError):
        return str(ts)


def totals(items: list, rate_bp: int, small: bool) -> tuple:
    """items: [{name, description, quantity, unit_price_eur}] -> (Positionen für die API, netto, Steuer, brutto) in Cent."""
    if not items:
        raise AppError("Mindestens eine Position angeben.")
    rows, subtotal = [], 0
    for it in items:
        if not isinstance(it, dict) or not it.get("name"):
            raise AppError("Jede Position braucht name, quantity und unit_price_eur.")
        qty = int(it.get("quantity") or 1)
        if qty != float(it.get("quantity") or 1):
            raise AppError("NextLedger kennt nur ganze Mengen. Bitte Menge und Einzelpreis entsprechend wählen.")
        unit = cents(it.get("unit_price_eur") or 0)
        rows.append({"positionType": "custom", "name": str(it["name"]), "description": str(it.get("description") or ""),
                     "quantity": qty, "unitPriceCents": unit, "totalCents": qty * unit, "taxRateBp": None})
        subtotal += qty * unit
    tax = 0 if small else int(round(subtotal * rate_bp / 10000))
    return rows, subtotal, tax, subtotal + tax
