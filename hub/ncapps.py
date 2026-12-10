"""Nextcloud-Apps: School Planner, NextLedger, Kochbuch (Cookbook) und Familytable."""
import datetime as dt
import hashlib
import re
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
            msg = ""
            try:
                body = r.json()
                msg = (body.get("error") or body.get("msg") or "") if isinstance(body, dict) else ""
            except Exception:
                pass
            raise AppError(f"In {self.label} nicht gefunden{': ' + msg if msg else ''}. "
                           "Ist die App installiert und stimmt die Nummer?")
        if r.status_code >= 400:
            msg = ""
            try:
                body = r.json()
                msg = body.get("message") or body.get("error") or body.get("msg") or ""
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


# ======================= Kochbuch (Cookbook) =======================

def minutes_to_iso(value) -> str | None:
    """Minuten als ISO-8601-Dauer, wie Cookbook sie speichert (PT1H20M). 0/None = keine Angabe."""
    if value in (None, "", 0):
        return None
    m = int(value)
    if m < 0 or m > 60 * 24 * 14:
        raise AppError("Zeitangaben bitte in Minuten (0 bis 20160).")
    return f"PT{m // 60}H{m % 60}M"


def iso_to_minutes(value) -> int | None:
    if not value or not isinstance(value, str):
        return None
    mt = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value.strip().upper())
    if not mt:
        return None
    d, h, m, _ = (int(x or 0) for x in mt.groups())
    return d * 1440 + h * 60 + m or None


def keyword_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    return [k.strip() for k in value if str(k).strip()]


def _texts(value) -> list:
    """Zutaten, Schritte, Werkzeuge: Cookbook speichert meist Text, manchmal schema.org-Objekte."""
    out = []
    for v in value or []:
        if isinstance(v, dict):
            v = v.get("text") or v.get("name") or ""
        v = str(v).strip()
        if v:
            out.append(v)
    return out


class Cookbook(NcApp):
    app = "cookbook"
    label = "Kochbuch"
    # Felder, die nur die Anzeige liefert und die beim Speichern nicht zurückgeschickt werden
    _VIEW_ONLY = ("imageUrl", "imagePlaceholderUrl", "printImage")

    def link(self, recipe_id) -> str:
        return self.base[: -len("/api")] + f"/#/recipe/{recipe_id}"

    def stubs(self, query: str = "", category=None, keyword: str = "") -> list:
        if query:
            rows = self.call("GET", "/v1/search/" + requests.utils.quote(query, safe=""))
        elif category is not None:
            rows = self.call("GET", "/v1/category/" + requests.utils.quote(category or "_", safe=""))
        elif keyword:
            rows = self.call("GET", "/v1/tags/" + requests.utils.quote(keyword, safe=""))
        else:
            rows = self.call("GET", "/v1/recipes")
        return rows or []

    def raw(self, recipe_id) -> dict:
        r = self.call("GET", f"/v1/recipes/{int(recipe_id)}")
        if not isinstance(r, dict):
            raise AppError("Unlesbare Antwort vom Kochbuch.")
        return r

    def stored(self, recipe_id) -> dict:
        """Das Rezept so, wie es zurückgeschrieben werden kann (ohne reine Anzeigefelder)."""
        r = dict(self.raw(recipe_id))
        for k in self._VIEW_ONLY:
            r.pop(k, None)
        r["id"] = str(r.get("id") or recipe_id)
        return r

    def save(self, recipe: dict) -> str:
        """Ganzes Rezept speichern (Cookbook ersetzt immer das ganze Rezept). Liefert die Rezeptnummer."""
        if recipe.get("id"):
            rid = self.call("PUT", f"/v1/recipes/{int(recipe['id'])}", recipe)
        else:
            rid = self.call("POST", "/v1/recipes", recipe)
        return str(rid)


def recipe_view(cb: Cookbook, r: dict, full: bool = True) -> dict:
    out = {"id": str(r.get("id") or r.get("recipe_id") or ""), "name": r.get("name") or "",
           "kategorie": r.get("recipeCategory") or "", "schlagworte": keyword_list(r.get("keywords")),
           "geaendert": (r.get("dateModified") or "")[:10]}
    if full:
        out.update(
            portionen=r.get("recipeYield"), beschreibung=r.get("description") or "",
            vorbereitung_min=iso_to_minutes(r.get("prepTime")), kochen_min=iso_to_minutes(r.get("cookTime")),
            gesamt_min=iso_to_minutes(r.get("totalTime")),
            zutaten=_texts(r.get("recipeIngredient")), zubereitung=_texts(r.get("recipeInstructions")),
            werkzeuge=_texts(r.get("tool")), quelle=r.get("url") or "", bild=bool(r.get("image")),
            link=cb.link(out["id"]))
    return out


# ======================= Familytable =======================

WEEKDAYS = {"montag": 1, "dienstag": 2, "mittwoch": 3, "donnerstag": 4, "freitag": 5, "samstag": 6, "sonntag": 7,
            "mo": 1, "di": 2, "mi": 3, "do": 4, "fr": 5, "sa": 6, "so": 7}
WEEKDAY_NAMES = {v: k.capitalize() for k, v in WEEKDAYS.items() if len(k) > 2}


def weekday(value) -> int:
    if isinstance(value, int) or str(value).strip().isdigit():
        n = int(value)
    else:
        n = WEEKDAYS.get(str(value).strip().lower().rstrip("."), 0)
    if not 1 <= n <= 7:
        raise AppError(f"Wochentag '{value}' unbekannt (Montag bis Sonntag oder 1 bis 7).")
    return n


def iso_week(value: str) -> str | None:
    """'' = aktuelle Woche; '2026-W51' oder ein Datum in der Woche."""
    value = (value or "").strip()
    if not value:
        return None
    if re.fullmatch(r"\d{4}-W\d{2}", value.upper()):
        return value.upper()
    try:
        y, w, _ = dt.date.fromisoformat(value).isocalendar()
    except ValueError:
        raise AppError(f"Woche '{value}' unverständlich (z. B. 2026-W51 oder ein Datum wie 2026-12-14).") from None
    return f"{y}-W{w:02d}"


class Family(NcApp):
    app = "familytable"
    label = "Familytable"

    def families(self) -> list:
        return self.call("GET", "/v1/families") or []

    def pick(self, family_id: int = 0) -> dict:
        """Die gewünschte Familie (mit Mitgliedern). Ohne Angabe die einzige, sonst eine Rückfrage."""
        fams = self.families()
        if not fams:
            raise AppError("Das Konto ist in Familytable noch in keiner Familie. Eine Familie legt man in der App an.")
        if family_id:
            hit = next((f for f in fams if int(f["id"]) == int(family_id)), None)
            if not hit:
                raise AppError("Familie nicht gefunden. Vorhanden: " + ", ".join(f"{f['name']} (id {f['id']})" for f in fams))
        elif len(fams) == 1:
            hit = fams[0]
        else:
            raise AppError("Mehrere Familien vorhanden, bitte family_id angeben: "
                           + ", ".join(f"{f['name']} (id {f['id']})" for f in fams))
        return self.call("GET", f"/v1/families/{int(hit['id'])}")

    def path(self, fam: dict, rest: str) -> str:
        return f"/v1/families/{int(fam['id'])}{rest}"

    def meal(self, fam: dict, value) -> int:
        meals = fam.get("meals") or []
        if isinstance(value, int) or str(value).strip().isdigit():
            i = int(value)
            if 0 <= i < len(meals):
                return i
        else:
            want = str(value).strip().lower()
            for i, name in enumerate(meals):
                if name.lower() == want:
                    return i
        raise AppError(f"Mahlzeit '{value}' gibt es nicht. Vorhanden: "
                       + ", ".join(f"{n} ({i})" for i, n in enumerate(meals)))

    def member(self, fam: dict, value: str) -> str:
        want = str(value).strip().lower()
        for m in fam.get("members") or []:
            if want in (m["uid"].lower(), (m.get("displayName") or "").lower(), (m.get("nickname") or "").lower()):
                return m["uid"]
        raise AppError(f"Mitglied '{value}' gibt es nicht. Vorhanden: "
                       + ", ".join(m.get("displayName") or m["uid"] for m in fam.get("members") or []))

    def plan(self, fam: dict, week: str | None = None) -> dict:
        return self.call("GET", self.path(fam, "/plan"), params={"week": week} if week else None)

    def find_proposal(self, fam: dict, proposal_id: int, weeks: int = 4):
        """Sucht einen Vorschlag in der aktuellen und den folgenden Wochen: (Plan, Tag, Mahlzeit, Vorschlag)."""
        week = None
        for _ in range(weeks):
            p = self.plan(fam, week)
            for d in p.get("days") or []:
                for m in d.get("meals") or []:
                    for pr in m.get("proposals") or []:
                        if int(pr["id"]) == int(proposal_id):
                            return p, d, m, pr
            week = p.get("nextWeek")
        raise AppError(f"Vorschlag {proposal_id} nicht gefunden (gesucht in dieser und den nächsten {weeks - 1} Wochen).")

    def shopping(self, fam: dict) -> dict:
        return self.call("GET", self.path(fam, "/shopping"))


def decision_body(decision: dict) -> dict:
    """Eine frühere Festlegung so, dass sie sich wieder herstellen lässt."""
    if decision.get("proposalId"):
        return {"proposalId": int(decision["proposalId"])}
    body = {"date": decision["date"], "meal": int(decision["meal"])}
    if decision.get("recipeId"):
        body["recipeId"] = str(decision["recipeId"])
    else:
        body["title"] = decision.get("title") or ""
    return body


def item_view(it: dict) -> dict:
    d = it.get("display") or {}
    return {"id": it["id"], "name": it.get("name"), "icon": it.get("icon") or "",
            "kaufen": d.get("open") or "", "benoetigt": d.get("quantity") or "", "da": d.get("have") or "",
            "notiz": it.get("note") or "", "erledigt": bool(it.get("done")),
            "aus_plan": it.get("source") or "" if it.get("fromPlan") else ""}


def item_restore(it: dict) -> dict:
    """Werte, mit denen ein Artikel wieder angelegt oder zurückgesetzt wird."""
    return {"name": it.get("name"), "quantity": it.get("quantity"), "unit": it.get("unit"),
            "haveQuantity": it.get("haveQuantity"), "note": it.get("note")}
