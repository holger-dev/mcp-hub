"""Nextcloud-Dateien über WebDAV."""
import datetime as dt
import email.utils
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlparse
from xml.sax.saxutils import escape

import requests

D, OC = "DAV:", "http://owncloud.org/ns"
MAX_READ = 20 * 1024 * 1024
PROPS = ("<d:resourcetype/><d:getcontentlength/><d:getlastmodified/><d:getcontenttype/><oc:size/><oc:fileid/>")


class FilesError(Exception):
    pass


def clean(path: str) -> list:
    """Zerlegt einen Pfad in Teile und verbietet Sprünge nach oben."""
    parts = [p for p in (path or "").replace("\\", "/").split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise FilesError("Pfade mit '..' sind nicht erlaubt.")
    return parts


class Files:
    def __init__(self, base_url: str, user: str, password: str, root: str = ""):
        self.base = base_url.rstrip("/")
        self.s = requests.Session()
        self.s.auth = (user, password)
        self.s.headers.update({"User-Agent": "mcp-hub/1.0", "OCS-APIRequest": "true"})
        self.login = user
        self.root = clean(root)          # optionaler Ordner, auf den der Zugriff beschränkt ist
        self._uid = None

    # --- Grundlagen ---

    def req(self, method, url, ok, data=None, headers=None):
        try:
            r = self.s.request(method, url, data=data, headers=headers or {}, timeout=120)
        except requests.RequestException as e:
            raise FilesError(f"Nextcloud nicht erreichbar: {type(e).__name__}") from None
        if r.status_code == 401:
            raise FilesError("Anmeldung abgelehnt (Benutzername oder App-Passwort falsch).")
        if r.status_code == 403:
            raise FilesError("Keine Berechtigung für diese Datei oder diesen Ordner.")
        if r.status_code == 404:
            raise FilesError("Datei oder Ordner nicht gefunden.")
        if r.status_code == 507:
            raise FilesError("Der Speicherplatz in der Nextcloud ist voll.")
        if r.status_code not in ok:
            raise FilesError(f"Nextcloud meldet Status {r.status_code} bei {method}.")
        return r

    def uid(self) -> str:
        """Die Kennung des Nutzers im Dateipfad; sie kann vom Anmeldenamen abweichen (z. B. bei Login per Mail)."""
        if self._uid is None:
            self._uid = self.login
            try:
                r = self.req("PROPFIND", self.base + "/remote.php/dav/", (207,),
                             '<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop></d:propfind>',
                             {"Depth": "0", "Content-Type": "application/xml"})
                el = ET.fromstring(r.content).find(f".//{{{D}}}current-user-principal/{{{D}}}href")
                if el is not None and el.text:
                    self._uid = unquote(el.text.rstrip("/").split("/")[-1]) or self.login
            except (FilesError, ET.ParseError):
                pass
        return self._uid

    def dav_path(self, path: str) -> str:
        return "/remote.php/dav/files/" + "/".join(quote(p, safe="") for p in [self.uid()] + self.root + clean(path))

    def url(self, path: str) -> str:
        return self.base + self.dav_path(path)

    def shown(self, href: str) -> str:
        """Macht aus einer Server-Adresse wieder den Pfad, wie ihn der Nutzer kennt."""
        parts = [unquote(p) for p in urlparse(href).path.split("/") if p]
        try:
            i = parts.index("files")
            parts = parts[i + 2 + len(self.root):]
        except ValueError:
            pass
        return "/" + "/".join(parts)

    def _rows(self, r) -> list:
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise FilesError("Unlesbare Antwort von der Nextcloud.") from None
        out = []
        for resp in root.findall(f"{{{D}}}response"):
            href = resp.findtext(f"{{{D}}}href") or ""
            props = {}
            for ps in resp.findall(f"{{{D}}}propstat"):
                prop = ps.find(f"{{{D}}}prop")
                if prop is not None and " 200" in (ps.findtext(f"{{{D}}}status") or " 200"):
                    for el in prop:
                        props[el.tag] = el
            rt = props.get(f"{{{D}}}resourcetype")
            folder = rt is not None and rt.find(f"{{{D}}}collection") is not None
            size = props.get(f"{{{OC}}}size") if folder else props.get(f"{{{D}}}getcontentlength")
            mod = props.get(f"{{{D}}}getlastmodified")
            when = ""
            if mod is not None and mod.text:
                try:
                    when = email.utils.parsedate_to_datetime(mod.text).astimezone().strftime("%Y-%m-%d %H:%M")
                except (TypeError, ValueError):
                    when = mod.text
            ctype = props.get(f"{{{D}}}getcontenttype")
            path = self.shown(href)
            out.append({"pfad": path, "name": path.rstrip("/").split("/")[-1], "art": "ordner" if folder else "datei",
                        "bytes": int(size.text) if size is not None and (size.text or "").isdigit() else None,
                        "geaendert": when, "typ": ctype.text if ctype is not None and not folder else ""})
        return out

    # --- Lesen ---

    def listing(self, path: str) -> list:
        r = self.req("PROPFIND", self.url(path), (207,),
                     f'<d:propfind xmlns:d="DAV:" xmlns:oc="{OC}"><d:prop>{PROPS}</d:prop></d:propfind>',
                     {"Depth": "1", "Content-Type": "application/xml"})
        rows = self._rows(r)
        me = "/" + "/".join(clean(path))
        rows = [x for x in rows if x["pfad"].rstrip("/") != me.rstrip("/")]
        return sorted(rows, key=lambda x: (x["art"] != "ordner", x["name"].lower()))

    def info(self, path: str) -> dict:
        r = self.req("PROPFIND", self.url(path), (207,),
                     f'<d:propfind xmlns:d="DAV:" xmlns:oc="{OC}"><d:prop>{PROPS}</d:prop></d:propfind>',
                     {"Depth": "0", "Content-Type": "application/xml"})
        rows = self._rows(r)
        if not rows:
            raise FilesError("Datei oder Ordner nicht gefunden.")
        return rows[0]

    def exists(self, path: str) -> bool:
        try:
            self.info(path)
            return True
        except FilesError as e:
            if "nicht gefunden" in str(e):
                return False
            raise

    def search(self, term: str, path: str = "", limit: int = 50) -> list:
        scope = "/files/" + "/".join([self.uid()] + self.root + clean(path))
        body = (f'<d:searchrequest xmlns:d="DAV:" xmlns:oc="{OC}"><d:basicsearch>'
                f'<d:select><d:prop>{PROPS}</d:prop></d:select>'
                f'<d:from><d:scope><d:href>{escape(scope)}</d:href><d:depth>infinity</d:depth></d:scope></d:from>'
                f'<d:where><d:like><d:prop><d:displayname/></d:prop><d:literal>%{escape(term)}%</d:literal></d:like></d:where>'
                f'<d:orderby><d:order><d:prop><d:getlastmodified/></d:prop><d:descending/></d:order></d:orderby>'
                f'<d:limit><d:nresults>{int(limit)}</d:nresults></d:limit></d:basicsearch></d:searchrequest>')
        r = self.req("SEARCH", self.base + "/remote.php/dav/", (207,), body.encode("utf-8"), {"Content-Type": "text/xml"})
        return self._rows(r)

    def read(self, path: str) -> tuple:
        meta = self.info(path)
        if meta["art"] == "ordner":
            raise FilesError("Das ist ein Ordner, keine Datei.")
        if (meta["bytes"] or 0) > MAX_READ:
            raise FilesError(f"Die Datei ist mit {meta['bytes'] // (1024 * 1024)} MB zu groß (Grenze 20 MB).")
        r = self.req("GET", self.url(path), (200,))
        return meta["name"], meta["typ"] or r.headers.get("Content-Type", "application/octet-stream").split(";")[0], r.content

    # --- Schreiben ---

    def write(self, path: str, data: bytes):
        self.req("PUT", self.url(path), (201, 204), data)

    def mkdir(self, path: str):
        """Legt einen Ordner an, samt fehlender Oberordner."""
        parts = clean(path)
        for i in range(1, len(parts) + 1):
            sub = "/".join(parts[:i])
            if not self.exists(sub):
                self.req("MKCOL", self.url(sub), (201,))

    def move(self, path: str, target: str, copy: bool = False):
        if not clean(path) or not clean(target):
            raise FilesError("Der oberste Ordner selbst lässt sich nicht verschieben oder überschreiben.")
        self.req("COPY" if copy else "MOVE", self.url(path), (201, 204),
                 headers={"Destination": self.url(target), "Overwrite": "F"})

    def delete(self, path: str):
        if not clean(path):
            raise FilesError("Der oberste Ordner lässt sich nicht löschen.")
        self.req("DELETE", self.url(path), (204,))

    def share_to_deck(self, path: str, card_id: int):
        """Hängt eine vorhandene Datei an eine Deck-Karte, so wie es die Deck-Oberfläche tut (Freigabe an die Karte)."""
        full = "/" + "/".join(self.root + clean(path))
        try:
            r = self.s.post(self.base + "/ocs/v2.php/apps/files_sharing/api/v1/shares",
                            data={"path": full, "shareType": 12, "shareWith": str(int(card_id))},
                            headers={"Accept": "application/json"}, timeout=60)
        except requests.RequestException as e:
            raise FilesError(f"Nextcloud nicht erreichbar: {type(e).__name__}") from None
        if r.status_code >= 400:
            try:
                msg = r.json()["ocs"]["meta"].get("message", "")
            except Exception:
                msg = ""
            raise FilesError(f"Anhängen an die Karte abgelehnt (Status {r.status_code}). {msg}".strip())
