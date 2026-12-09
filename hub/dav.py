"""CalDAV/CardDAV-Anbindung samt kleinem iCalendar/vCard-Parser."""
import hashlib
import datetime as dt
import re
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests

D, C, A = "DAV:", "urn:ietf:params:xml:ns:caldav", "urn:ietf:params:xml:ns:carddav"
CS = "http://calendarserver.org/ns/"
NS = f'xmlns:d="{D}" xmlns:c="{C}" xmlns:a="{A}" xmlns:s="{CS}"'
_CACHE = {}   # (Nutzer, Adresse, Art) -> (Zeit, Passwort-Hash, Sammlungen, Suchprotokoll); 10 Minuten gültig


_BAD_XML = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]|&#(?:x0*(?:[0-8bcBC]|0?[eEfF]|1[0-9a-fA-F])|0*(?:[0-8]|1[124-9]|2[0-9]|3[01]));")


class DavError(Exception):
    pass


# ---------- iCalendar / vCard ----------

class Comp:
    def __init__(self, name):
        self.name, self.props, self.children = name.upper(), [], []

    def get(self, name, default=None):
        for n, p, v in self.props:
            if n.split(".")[-1].upper() == name:
                return v
        return default

    def get_all(self, name):
        return [(p, v) for n, p, v in self.props if n.split(".")[-1].upper() == name]

    def param(self, name):
        for n, p, v in self.props:
            if n.split(".")[-1].upper() == name:
                return p
        return ""

    def set(self, name, value, params=""):
        self.remove(name)
        self.props.append((name, params, value))

    def remove(self, name):
        self.props = [x for x in self.props if x[0].split(".")[-1].upper() != name]

    def find(self, name):
        return [c for c in self.children if c.name == name]


def _split_head(line: str):
    quoted = False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            return line[:i], line[i + 1:]
    return line, ""


def parse(text: str) -> list:
    text = re.sub(r"\r?\n[ \t]", "", text)
    roots, stack = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        head, value = _split_head(line)
        name, _, params = head.partition(";")
        up = name.upper()
        if up == "BEGIN":
            c = Comp(value.strip())
            (stack[-1].children if stack else roots).append(c)
            stack.append(c)
        elif up == "END":
            if stack:
                stack.pop()
        elif stack:
            stack[-1].props.append((name, params, value))
    return roots


def _fold(line: str) -> str:
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 73:
            out.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    out.append(cur)
    return "\r\n".join(out)


def serialize(comp: Comp) -> str:
    lines = ["BEGIN:" + comp.name]
    for n, p, v in comp.props:
        lines.append(_fold(n + (";" + p if p else "") + ":" + v))
    body = "\r\n".join(lines) + "\r\n"
    for c in comp.children:
        body += serialize(c)
    return body + "END:" + comp.name + "\r\n"


def esc(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def unesc(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], s or "")


def show_time(params: str, value: str, tz: str = "", end_of_all_day: bool = False) -> str:
    """Zeigt Zeiten in der Zeitzone des Dienstes. Ganztägiges Ende wird als letzter Tag (einschließlich) gezeigt."""
    m = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z?))?", value or "")
    if not m:
        return value or ""
    if not m[4]:
        day = dt.date(int(m[1]), int(m[2]), int(m[3]))
        if end_of_all_day:
            day -= dt.timedelta(days=1)
        return day.isoformat()
    stamp = dt.datetime(*(int(m[i]) for i in range(1, 7)))
    tzid = re.search(r"TZID=([^;:]+)", params or "")
    try:
        if m[7]:
            src = dt.timezone.utc
        elif tzid:
            src = ZoneInfo(tzid[1].strip('"'))
        else:
            src = None
        if src is not None and tz:
            stamp = stamp.replace(tzinfo=src).astimezone(ZoneInfo(tz)).replace(tzinfo=None)
            return stamp.strftime("%Y-%m-%dT%H:%M")
    except Exception:
        pass
    out = stamp.strftime("%Y-%m-%dT%H:%M")
    return out + ("Z" if m[7] else (f" [{tzid[1].strip(chr(34))}]" if tzid else ""))


def to_utc(local: str, tz: str) -> str:
    try:
        d = dt.datetime.fromisoformat(local)
    except ValueError:
        raise DavError(f"Zeit bitte als JJJJ-MM-TTTHH:MM angeben, nicht '{local}'.") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=ZoneInfo(tz))
    return d.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def time_props(start: str, end: str, all_day: bool, tz: str) -> list:
    if all_day:
        try:
            s = dt.date.fromisoformat(start[:10])
            e = dt.date.fromisoformat((end or start)[:10]) + dt.timedelta(days=1)
        except ValueError:
            raise DavError("Ganztägige Termine brauchen Daten im Format JJJJ-MM-TT.") from None
        return [("DTSTART", "VALUE=DATE", s.strftime("%Y%m%d")), ("DTEND", "VALUE=DATE", e.strftime("%Y%m%d"))]
    if not end:
        raise DavError("Ende des Termins fehlt.")
    return [("DTSTART", "", to_utc(start, tz)), ("DTEND", "", to_utc(end, tz))]


def _offset(td) -> str:
    total = int(td.total_seconds() // 60)
    return f"{'+' if total >= 0 else '-'}{abs(total) // 60:02d}{abs(total) % 60:02d}"


def vtimezone(tzname: str, year: int) -> Comp:
    """Baut die Zeitzonen-Beschreibung, die ein Serientermin mit Ortszeit braucht (Sommer-/Winterzeit)."""
    import calendar
    tz = ZoneInfo(tzname)
    comp = Comp("VTIMEZONE")
    comp.props = [("TZID", "", tzname)]
    t = dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc)
    prev = t.astimezone(tz).utcoffset()
    for _ in range(366 * 24):
        t += dt.timedelta(hours=1)
        cur = t.astimezone(tz).utcoffset()
        if cur != prev:
            wall = (t + prev).replace(tzinfo=None)   # Ortszeit unmittelbar vor der Umstellung
            sub = Comp("DAYLIGHT" if cur > prev else "STANDARD")
            last = wall.day + 7 > calendar.monthrange(wall.year, wall.month)[1]
            nth = -1 if last else (wall.day - 1) // 7 + 1
            day = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"][wall.weekday()]
            sub.props = [("DTSTART", "", wall.replace(year=1970).strftime("%Y%m%dT%H%M%S")),
                         ("TZOFFSETFROM", "", _offset(prev)), ("TZOFFSETTO", "", _offset(cur)),
                         ("RRULE", "", f"FREQ=YEARLY;BYMONTH={wall.month};BYDAY={nth}{day}")]
            comp.children.append(sub)
            prev = cur
    if not comp.children:
        sub = Comp("STANDARD")
        sub.props = [("DTSTART", "", "19700101T000000"), ("TZOFFSETFROM", "", _offset(prev)),
                     ("TZOFFSETTO", "", _offset(prev))]
        comp.children.append(sub)
    return comp


def local_stamp(value: str, tz: str) -> str:
    try:
        d = dt.datetime.fromisoformat(value)
    except ValueError:
        raise DavError(f"Zeit bitte als JJJJ-MM-TTTHH:MM angeben, nicht '{value}'.") from None
    if d.tzinfo is not None:
        d = d.astimezone(ZoneInfo(tz)).replace(tzinfo=None)
    return d.strftime("%Y%m%dT%H%M%S")


def adr_text(value: str) -> str:
    parts = [unesc(x).strip() for x in re.split(r"(?<!\\);", value or "")]
    return ", ".join(x for x in parts if x)


def end_from_duration(start: str, duration: str) -> str:
    """Rechnet DTSTART plus DURATION (z. B. PT1H30M, P2D, P1W) in einen DTEND-Wert um."""
    m = re.fullmatch(r"([+-]?)P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", (duration or "").strip())
    s = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z?))?", start or "")
    if not m or not s or m[1] == "-":
        return ""
    delta = dt.timedelta(weeks=int(m[2] or 0), days=int(m[3] or 0), hours=int(m[4] or 0),
                         minutes=int(m[5] or 0), seconds=int(m[6] or 0))
    if not s[4]:
        return (dt.date(int(s[1]), int(s[2]), int(s[3])) + delta).strftime("%Y%m%d")
    return (dt.datetime(*(int(s[i]) for i in range(1, 7))) + delta).strftime("%Y%m%dT%H%M%S") + (s[7] or "")


def event_summary(ev: Comp, tz: str = "") -> dict:
    start = ev.get("DTSTART", "")
    all_day = "T" not in start
    end = ev.get("DTEND", "") or end_from_duration(start, ev.get("DURATION", ""))
    return {
        "uid": ev.get("UID", ""),
        "summary": unesc(ev.get("SUMMARY", "")),
        "start": show_time(ev.param("DTSTART"), start, tz),
        "end": show_time(ev.param("DTEND") or ev.param("DTSTART"), end, tz, end_of_all_day=all_day) if end else "",
        "all_day": all_day,
        "location": unesc(ev.get("LOCATION", "")),
        "description": unesc(ev.get("DESCRIPTION", ""))[:500],
        "recurring": bool(ev.get("RRULE") or ev.get("RECURRENCE-ID")),
        "rrule": ev.get("RRULE", ""),
        "status": ev.get("STATUS", ""),
    }


def contact_summary(card: Comp) -> dict:
    return {
        "name": unesc(card.get("FN", "")),
        "emails": [v for _, v in card.get_all("EMAIL")],
        "phones": [v for _, v in card.get_all("TEL")],
        "org": unesc(card.get("ORG", "")).replace(";", ", ").strip(", "),
        "note": unesc(card.get("NOTE", ""))[:300],
        "addresses": [a for a in (adr_text(v) for _, v in card.get_all("ADR")) if a],
        "birthday": card.get("BDAY", ""),
        "uid": card.get("UID", ""),
        "has_photo": bool(card.get("PHOTO")),
        "is_group": (card.get("X-ADDRESSBOOKSERVER-KIND", "") or card.get("KIND", "")).lower() == "group",
    }


def clean_etag(etag: str) -> str:
    """Macht aus W/"abc-gzip" wieder "abc"."""
    etag = (etag or "").strip()
    if etag.startswith("W/"):
        etag = etag[2:]
    return re.sub(r'-(gzip|br|zstd|deflate)"$', '"', etag)


def forget_cache():
    _CACHE.clear()


# ---------- WebDAV ----------

class Dav:
    def __init__(self, user: str, password: str):
        self.s = requests.Session()
        self.s.auth = (user, password)
        self.s.headers["User-Agent"] = "mcp-hub/1.0"
        self.trace = []

    def req(self, method, url, body=None, headers=None, ok=(200, 201, 204, 207)):
        h = dict(headers or {})
        if body is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/xml; charset=utf-8"
        try:
            r = self.s.request(method, url, data=body.encode("utf-8") if isinstance(body, str) else body,
                               headers=h, timeout=40)
        except requests.RequestException as e:
            raise DavError(f"Server nicht erreichbar ({urlparse(url).netloc}): {type(e).__name__}") from None
        if r.status_code == 401:
            raise DavError("Anmeldung abgelehnt (Benutzername oder App-Passwort falsch).")
        if r.status_code not in ok:
            raise DavError(f"{method} {urlparse(url).path} lieferte Status {r.status_code}.")
        return r

    def propfind(self, url, props: str, depth="0") -> list:
        r = self.req("PROPFIND", url, f'<d:propfind {NS}><d:prop>{props}</d:prop></d:propfind>', {"Depth": depth})
        return self.multistatus(r)

    @staticmethod
    def multistatus(r) -> list:
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            # Manche Server liefern Steuerzeichen aus Notizfeldern ungefiltert mit; die sind in XML verboten.
            cleaned = _BAD_XML.sub(b"", r.content).decode("utf-8", "replace").encode("utf-8")
            try:
                root = ET.fromstring(cleaned)
            except ET.ParseError as e:
                line, col = e.position
                rows = cleaned.split(b"\n")
                near = rows[line - 1][max(0, col - 60):col + 60] if 0 < line <= len(rows) else b""
                print(f"DAV-XML-Fehler: {e}; Status {r.status_code}; Typ {r.headers.get('Content-Type')}; "
                      f"Umgebung: {near!r}; Anfang: {cleaned[:200]!r}", file=sys.stderr, flush=True)
                raise DavError(f"Unlesbare Antwort vom Server ({e}). Einzelheiten stehen im Server-Log.") from None
        out = []
        for resp in root.findall(f"{{{D}}}response"):
            href = resp.findtext(f"{{{D}}}href") or ""
            props = {}
            for ps in resp.findall(f"{{{D}}}propstat"):
                prop = ps.find(f"{{{D}}}prop")
                if prop is not None and " 200" in (ps.findtext(f"{{{D}}}status") or " 200"):
                    for el in prop:
                        props[el.tag] = el
            out.append((urljoin(r.url, href), props))
        return out

    def _href(self, props, tag, base):
        el = props.get(tag)
        h = el.findtext(f"{{{D}}}href") if el is not None else None
        return urljoin(base, h) if h else None

    LIST_PROPS = ("<d:resourcetype/><d:displayname/><c:supported-calendar-component-set/>"
                  "<d:current-user-privilege-set/><d:current-user-principal/>")

    def _hrefs(self, props, tag, base) -> list:
        el = props.get(tag)
        if el is None:
            return []
        return [urljoin(base, h.text.strip()) for h in el.iter(f"{{{D}}}href") if h.text and h.text.strip()]

    def _try(self, url, props, depth="0") -> list:
        """PROPFIND, das bei fehlenden Rechten oder fehlenden Adressen leer zurückkommt statt abzubrechen."""
        try:
            r = self.req("PROPFIND", url, f'<d:propfind {NS}><d:prop>{props}</d:prop></d:propfind>',
                         {"Depth": depth}, ok=(207,))
            return self.multistatus(r)
        except DavError as e:
            if "Anmeldung abgelehnt" in str(e) or "nicht erreichbar" in str(e):
                raise
            self.trace.append(f"{urlparse(url).path}: {e}")
            return []

    def _found(self, rows, kind: str, source: str, out: dict):
        want = f"{{{C}}}calendar" if kind == "cal" else f"{{{A}}}addressbook"
        for u, props in rows:
            rt = props.get(f"{{{D}}}resourcetype")
            if rt is None or rt.find(want) is None:
                continue
            if kind == "cal":
                comps = props.get(f"{{{C}}}supported-calendar-component-set")
                names = [c.get("name") for c in comps] if comps is not None else ["VEVENT"]
                if "VEVENT" not in names:
                    continue
            u = u if u.endswith("/") else u + "/"
            if u in out:
                continue
            dn = props.get(f"{{{D}}}displayname")
            privs = props.get(f"{{{D}}}current-user-privilege-set")
            writable = None
            if privs is not None:
                have = {el.tag.split("}")[-1] for p in privs for el in p}
                writable = bool(have & {"write", "write-content", "bind", "all"})
            out[u] = {"name": (dn.text if dn is not None and dn.text else None) or u.rstrip("/").split("/")[-1],
                      "url": u, "quelle": source,
                      "rechte": "unbekannt" if writable is None else ("lesen und schreiben" if writable else "nur lesen")}

    def collections(self, url: str, kind: str) -> list:
        key = (self.s.auth[0], url, kind)
        hit = _CACHE.get(key)
        proof = hashlib.sha256(self.s.auth[1].encode()).hexdigest()      # Treffer nur mit denselben Zugangsdaten
        if hit and time.time() - hit[0] < 600 and hit[1] == proof:
            self.trace = list(hit[3])
            return hit[2]
        cols = self._collections(url, kind)
        _CACHE[key] = (time.time(), proof, cols, list(self.trace))
        return cols

    def _collections(self, url: str, kind: str) -> list:
        """Findet alle Kalender (kind='cal') oder Adressbücher (kind='card') des Kontos:
        1. die eingetragene Adresse selbst, falls sie direkt auf eine Sammlung zeigt,
        2. die eigenen Sammlungen des angemeldeten Nutzers,
        3. die Sammlungen aller Gruppen und Freigaben, die der Server für den Nutzer nennt."""
        self.trace = []
        url = url if url.endswith("/") else url + "/"
        home_tag = f"{{{C}}}calendar-home-set" if kind == "cal" else f"{{{A}}}addressbook-home-set"
        out = {}
        # 1. eingetragene Adresse (hier darf ein Fehler auffallen: falsches Passwort, falsche Adresse)
        rows = self.propfind(url, self.LIST_PROPS, "0")
        self._found(rows, kind, "eingetragene Adresse", out)
        direct = bool(out)
        principal = None
        for u, props in rows:
            found = self._hrefs(props, f"{{{D}}}current-user-principal", u)
            if found:
                principal = found[0]
                break
        if not direct:
            self._found(self._try(url, self.LIST_PROPS, "1"), kind, "eingetragene Adresse", out)
        if not principal:
            self.trace.append("Server nennt keinen angemeldeten Nutzer (current-user-principal).")
            return list(out.values())
        # 2. und 3. eigene Sammlungen, Gruppen, Freigaben
        who = ("<c:calendar-home-set/><a:addressbook-home-set/><d:displayname/><d:group-membership/>"
               "<s:calendar-proxy-read-for/><s:calendar-proxy-write-for/>")
        homes, groups = [], []
        for u, props in self._try(principal, who):
            homes += [(h, "eigene") for h in self._hrefs(props, home_tag, u)]
            for tag in (f"{{{D}}}group-membership", f"{{{CS}}}calendar-proxy-read-for", f"{{{CS}}}calendar-proxy-write-for"):
                groups += self._hrefs(props, tag, u)
        groups = [g for g in dict.fromkeys(groups) if g.rstrip("/") != principal.rstrip("/")][:120]
        self.trace.append(f"Nutzer: {urlparse(principal).path}; Gruppen/Freigaben laut Server: {len(groups)}")
        for g in groups:
            for u, props in self._try(g, "<c:calendar-home-set/><a:addressbook-home-set/><d:displayname/>"):
                dn = props.get(f"{{{D}}}displayname")
                parts = [x for x in urlparse(g).path.split("/") if x]
                shared = bool(parts) and parts[-1].startswith("calendar-proxy-")
                if shared:
                    parts = parts[:-1]
                label = (dn.text if dn is not None and dn.text else None) or unquote(parts[-1] if parts else g)
                label = "öffentlich" if label == "+public" else label
                homes += [(h, f"{'Freigabe' if shared else 'Gruppe'} {label}") for h in self._hrefs(props, home_tag, u)]
        seen = set()
        for h, source in homes:
            if h in seen:
                continue
            seen.add(h)
            self._found(self._try(h, self.LIST_PROPS, "1"), kind, source, out)
        if not out:
            raise DavError("Der Server nennt keinen " + ("Kalender" if kind == "cal" else "Adressbuch")
                           + ". Suche: " + " | ".join(self.trace))
        rank = {"eingetragene Adresse": 0, "eigene": 1}
        return sorted(out.values(), key=lambda c: (rank.get(c["quelle"], 2), c["quelle"], c["name"].lower()))

    def pick(self, url: str, kind: str, wanted: str) -> dict:
        cols = self.collections(url, kind)
        what = "Kalender" if kind == "cal" else "Adressbuch"
        if not cols:
            raise DavError(f"Kein {what} gefunden.")
        if not wanted:
            if len(cols) == 1:
                return cols[0]
            raise DavError(f"Bitte {what} angeben. Vorhanden: " + ", ".join(c["name"] for c in cols))
        for c in cols:
            if wanted == c["url"] or wanted.rstrip("/") + "/" == c["url"]:
                return c
        hits = [c for c in cols if wanted.lower() == c["name"].lower()]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise DavError(f"Der Name '{wanted}' kommt mehrfach vor. Bitte die Adresse (url) angeben: "
                           + ", ".join(f"{c['quelle']}: {c['url']}" for c in hits))
        raise DavError(f"{what} '{wanted}' nicht gefunden. Vorhanden: " + ", ".join(c["name"] for c in cols))

    def owned(self, url: str, kind: str, item_url: str) -> str:
        """Stellt sicher, dass eine Adresse wirklich in einer Sammlung dieses Kontos liegt."""
        for c in self.collections(url, kind):
            if item_url.startswith(c["url"]) and len(item_url) > len(c["url"]):
                return c["url"]
        raise DavError("Diese Adresse gehört zu keinem Kalender oder Adressbuch dieses Dienstes.")

    def get(self, item_url: str) -> tuple:
        # Ohne Komprimierung abrufen: vorgeschaltete Webserver verändern beim Komprimieren die ETag-Kennung
        # (W/"…" oder Anhang -gzip), und damit schlägt die spätere Änderung mit "inzwischen geändert" fehl.
        r = self.req("GET", item_url, headers={"Accept-Encoding": "identity"}, ok=(200,))
        return r.content.decode("utf-8", "replace"), clean_etag(r.headers.get("ETag", ""))

    def put(self, item_url: str, body: str, ctype: str, etag: str = "", create: bool = False):
        h = {"Content-Type": ctype + "; charset=utf-8"}
        if create:
            h["If-None-Match"] = "*"
        elif etag:
            h["If-Match"] = etag
        r = self.req("PUT", item_url, body, h, ok=(200, 201, 204, 412))
        if r.status_code == 412:
            raise DavError("Eintrag existiert bereits." if create else
                           "Eintrag wurde inzwischen an anderer Stelle geändert. Bitte neu laden.")

    def delete(self, item_url: str, etag: str = ""):
        self.req("DELETE", item_url, headers={"If-Match": etag} if etag else {}, ok=(200, 204, 404))

    # --- Kalender ---

    def events(self, cal_url: str, start: str, end: str, tz: str) -> list:
        s, e = to_utc(start, tz), to_utc(end, tz)
        body = (f'<c:calendar-query {NS}><d:prop><d:getetag/><c:calendar-data><c:expand start="{s}" end="{e}"/>'
                f'</c:calendar-data></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
                f'<c:time-range start="{s}" end="{e}"/></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
        r = self.req("REPORT", cal_url, body, {"Depth": "1"})
        out = []
        for u, props in self.multistatus(r):
            data = props.get(f"{{{C}}}calendar-data")
            if data is None or not data.text:
                continue
            for cal in parse(data.text):
                for ev in cal.find("VEVENT"):
                    item = event_summary(ev, tz)
                    item["url"] = u
                    out.append(item)
        # Ganztägige Termine haben keine Zeitzone; der Server rechnet sie in UTC und liefert deshalb auch den
        # Vortag mit. Hier wird nach den Kalendertagen der Anfrage nachgefiltert.
        try:
            first = dt.datetime.fromisoformat(start)
            last = dt.datetime.fromisoformat(end)
            if first.tzinfo is None and last.tzinfo is None:
                first_day, last_day = first.date(), (last - dt.timedelta(microseconds=1)).date()
                out = [x for x in out if not x["all_day"] or
                       (x["start"] <= last_day.isoformat() and (x["end"] or x["start"]) >= first_day.isoformat())]
        except ValueError:
            pass
        out.sort(key=lambda x: x["start"])
        return out

    # --- Kontakte ---

    def cards(self, book_url: str) -> list:
        body = f'<a:addressbook-query {NS}><d:prop><d:getetag/><a:address-data/></d:prop><a:filter/></a:addressbook-query>'
        r = self.req("REPORT", book_url, body, {"Depth": "1"})
        out = []
        for u, props in self.multistatus(r):
            data = props.get(f"{{{A}}}address-data")
            if data is None or not data.text:
                continue
            cards = [c for c in parse(data.text) if c.name == "VCARD"]
            if cards:
                etag = props.get(f"{{{D}}}getetag")
                out.append({"url": u, "etag": etag.text if etag is not None else "", "card": cards[0],
                            "raw": data.text})
        return out


def new_event(summary, start, end, all_day, tz, location="", description="", rrule="") -> tuple:
    uid = str(uuid.uuid4())
    ev = Comp("VEVENT")
    ev.props = [("UID", "", uid), ("DTSTAMP", "", now_utc())]
    extra = []
    rrule = (rrule or "").strip().upper().removeprefix("RRULE:")
    if rrule:
        if not re.fullmatch(r"FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;[A-Z]+=[A-Z0-9,+:-]+)*", rrule):
            raise DavError("Wiederholungsregel bitte im iCalendar-Format, z. B. FREQ=WEEKLY;BYDAY=TU")
    if rrule and not all_day:
        # Serien bleiben in Ortszeit, damit sie bei der Zeitumstellung zur selben Uhrzeit stattfinden.
        if not end:
            raise DavError("Ende des Termins fehlt.")
        s = local_stamp(start, tz)
        ev.props += [("DTSTART", f"TZID={tz}", s), ("DTEND", f"TZID={tz}", local_stamp(end, tz))]
        extra = [vtimezone(tz, int(s[:4]))]
    else:
        ev.props += time_props(start, end, all_day, tz)
    if rrule:
        ev.props.append(("RRULE", "", rrule))
    ev.props.append(("SUMMARY", "", esc(summary)))
    if location:
        ev.props.append(("LOCATION", "", esc(location)))
    if description:
        ev.props.append(("DESCRIPTION", "", esc(description)))
    cal = Comp("VCALENDAR")
    cal.props = [("VERSION", "", "2.0"), ("PRODID", "", "-//mcp-hub//DE")]
    cal.children = extra + [ev]
    return uid, serialize(cal)


def new_card(name, emails=None, phones=None, org="", note="", birthday="", address=None) -> tuple:
    uid = str(uuid.uuid4())
    card = Comp("VCARD")
    card.props = [("VERSION", "", "3.0"), ("UID", "", uid), ("FN", "", esc(name))]
    set_card_fields(card, name=name, emails=emails or [], phones=phones or [], org=org, note=note,
                    birthday=birthday or None, address=address, new=True)
    return uid, serialize(card)


def set_card_fields(card: Comp, name=None, emails=None, phones=None, org=None, note=None, birthday=None,
                    address=None, new=False):
    """address: dict mit street, postal_code, city, country; ersetzt vorhandene Adressen."""
    if name is not None:
        card.set("FN", esc(name))
        parts = name.strip().rsplit(" ", 1)
        family, given = (parts[1], parts[0]) if len(parts) == 2 else (parts[0], "")
        card.set("N", f"{esc(family)};{esc(given)};;;")
    if emails is not None:
        card.remove("EMAIL")
        for e in emails:
            card.props.append(("EMAIL", "TYPE=INTERNET", e))
    if phones is not None:
        card.remove("TEL")
        for t in phones:
            card.props.append(("TEL", "TYPE=CELL", t))
    if org is not None and (org or not new):
        card.remove("ORG")
        if org:
            card.props.append(("ORG", "", esc(org)))
    if note is not None and (note or not new):
        card.remove("NOTE")
        if note:
            card.props.append(("NOTE", "", esc(note)))
    if birthday is not None:
        card.remove("BDAY")
        if birthday:
            try:
                day = dt.date.fromisoformat(birthday)
            except ValueError:
                raise DavError("Geburtstag bitte als JJJJ-MM-TT angeben.") from None
            card.props.append(("BDAY", "VALUE=date", day.isoformat()))
    if address is not None:
        card.remove("ADR")
        a = {k: (address.get(k) or "").strip() for k in ("street", "postal_code", "city", "country")}
        if any(a.values()):
            card.props.append(("ADR", "TYPE=HOME", ";;" + ";".join(
                esc(x) for x in (a["street"], a["city"], "", a["postal_code"], a["country"]))))
    card.set("REV", now_utc())
