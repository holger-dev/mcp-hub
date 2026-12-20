"""GitLab über die REST-Schnittstelle (api/v4), Anmeldung mit dem Personal Access Token eines eigenen Users.

Der Hub sieht nur Projekte, in denen dieser User Mitglied ist, und nie archivierte. Gelöscht wird nichts.
"""
import datetime as dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

CACHE_SECONDS = 60
PARALLEL = 5


class GitLabError(Exception):
    pass


class GitLab:
    def __init__(self, base_url: str, token: str, tz: str = "Europe/Berlin"):
        self.base = base_url.rstrip("/")
        self.tz = ZoneInfo(tz or "Europe/Berlin")
        self.s = requests.Session()
        self.s.headers.update({"PRIVATE-TOKEN": token, "Accept": "application/json", "User-Agent": "mcp-hub/3"})

    def call(self, method: str, path: str, data=None, params=None, _retry=True):
        try:
            r = self.s.request(method, self.base + "/api/v4" + path, json=data, params=params, timeout=30, allow_redirects=False)
        except requests.RequestException as e:
            raise GitLabError(f"GitLab nicht erreichbar: {type(e).__name__}") from None
        if r.status_code == 429 and _retry:
            try:
                wait = float(r.headers.get("Retry-After") or 1)
            except ValueError:
                wait = 1
            time.sleep(min(max(wait, 0), 20))
            return self.call(method, path, data, params, _retry=False)
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code < 400:
            return body, r.headers
        msg = ""
        if isinstance(body, dict):
            m = body.get("message") or body.get("error") or ""
            msg = m if isinstance(m, str) else "; ".join(f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}"
                                                          for k, v in m.items()) if isinstance(m, dict) else str(m)
        if r.status_code in (401, 403):
            raise GitLabError("GitLab-Token ungültig oder ohne Recht." + (f" ({msg})" if msg else ""))
        if r.status_code == 404:
            raise GitLabError("Projekt, Meilenstein oder Issue nicht gefunden.")
        if r.status_code == 429:
            raise GitLabError("GitLab bremst gerade (zu viele Anfragen). Bitte gleich noch einmal versuchen.")
        if r.status_code >= 500:
            raise GitLabError(f"upstream_error: GitLab meldet einen Serverfehler (Status {r.status_code}).")
        if r.status_code in (301, 302, 307, 308):
            raise GitLabError("GitLab leitet die Schnittstelle um. Bitte die Adresse genau so eintragen, wie sie im Browser steht.")
        raise GitLabError(f"GitLab lehnt ab (Status {r.status_code}). {msg}".strip())

    def get(self, path, **params):
        return self.call("GET", path, params=params or None)[0]

    def all(self, path, limit: int = 1000, **params):
        """Folgt x-next-page selbst; nach außen gibt es nur limit."""
        out, page = [], 1
        while True:
            rows, hdr = self.call("GET", path, params=dict(params, per_page=min(100, max(1, limit)), page=page))
            out += rows or []
            nxt = (hdr.get("x-next-page") or hdr.get("X-Next-Page") or "").strip()
            if len(out) >= limit or not nxt or not rows:
                return out[:limit]
            page = int(nxt)

    def me(self) -> dict:
        return self.get("/user")

    def token_info(self) -> dict:
        try:
            return self.get("/personal_access_tokens/self")
        except GitLabError:
            return {}

    def projects(self) -> list:
        rows = self.all("/projects", membership="true", archived="false", simple="true", order_by="last_activity_at", sort="desc")
        return [p for p in rows if not p.get("archived")]

    def when(self, ts):
        """GitLab liefert UTC; zurück geht ISO 8601 in der Zeitzone des Dienstes."""
        if not ts:
            return None
        try:
            return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(self.tz).isoformat(timespec="seconds")
        except ValueError:
            return ts

    def stats(self, pid: int, **params) -> dict:
        c = (self.get(f"/projects/{pid}/issues_statistics", scope="all", **params).get("statistics") or {}).get("counts") or {}
        return {"all": int(c.get("all") or 0), "closed": int(c.get("closed") or 0), "opened": int(c.get("opened") or 0)}


def pid_of(projekt) -> str:
    s = str(projekt).strip().strip("/")
    return s if s.isdigit() else quote(s, safe="")


# ---------------- Zwischenspeicher für gitlab_overview ----------------
# Schlüssel: (Konto, Dienst). Je Dienst die Projektliste und je Projekt der fertige Überblick, je 60 Sekunden.

_lock = threading.Lock()
_cache: dict = {}


def cached(key, sub, build):
    now = time.time()
    with _lock:
        hit = _cache.get(key, {}).get(sub)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    val = build()
    with _lock:
        _cache.setdefault(key, {})[sub] = (time.time(), val)
    return val


def forget(key, pid=None):
    """Nach jeder Änderung: Überblick des Projekts (und die Projektliste mit Zählern) sofort verwerfen."""
    with _lock:
        if pid is None:
            _cache.pop(key, None)
            return
        entries = _cache.get(key, {})
        for sub in list(entries):
            if sub == "projects" or (isinstance(sub, tuple) and sub[0] == int(pid)):
                entries.pop(sub, None)


def milestone_row(g: GitLab, m: dict, counts: dict | None = None) -> dict:
    row = {"id": m["id"], "iid": m.get("iid"), "titel": m.get("title"), "beschreibung": m.get("description") or "",
           "start": m.get("start_date"), "faellig": m.get("due_date"),
           "status": "aktiv" if m.get("state") == "active" else "geschlossen", "url": m.get("web_url")}
    if counts is not None:
        row.update(issues_gesamt=counts["all"], issues_erledigt=counts["closed"])
    return row


def issue_row(g: GitLab, i: dict) -> dict:
    ms = i.get("milestone") or None
    return {"iid": i["iid"], "titel": i.get("title"), "status": "offen" if i.get("state") == "opened" else "geschlossen",
            "labels": i.get("labels") or [], "meilenstein": ms["title"] if ms else None, "meilenstein_id": ms["id"] if ms else None,
            "faellig": i.get("due_date"), "zugewiesen": [a.get("username") for a in i.get("assignees") or []],
            "erstellt": g.when(i.get("created_at")), "aktualisiert": g.when(i.get("updated_at")), "url": i.get("web_url")}


def due_key(x: dict):
    return (x.get("due_date") or x.get("faellig") or "9999-99-99", x.get("iid") or 0)


def project_overview(g: GitLab, p: dict, per_ms: int) -> dict:
    pid = p["id"]
    total = g.stats(pid)
    none = g.stats(pid, milestone="None")
    out = {"id": pid, "pfad": p.get("path_with_namespace"), "name": p.get("name"), "url": p.get("web_url"),
           "letzte_aktivitaet": g.when(p.get("last_activity_at")), "offene_issues": total["opened"],
           "ohne_meilenstein": none["opened"], "meilensteine": []}
    for m in sorted(g.all(f"/projects/{pid}/milestones", state="active"), key=lambda m: (m.get("due_date") or "9999-99-99", m["id"])):
        c = g.stats(pid, milestone=m["title"])
        row = milestone_row(g, m, c)
        row.pop("status")
        opened = g.all(f"/projects/{pid}/issues", limit=100, state="opened", milestone=m["title"], order_by="due_date", sort="asc")
        row["offene"] = [{"iid": i["iid"], "titel": i.get("title"), "labels": i.get("labels") or [], "faellig": i.get("due_date"),
                          "url": i.get("web_url")} for i in sorted(opened, key=due_key)[:per_ms]]
        out["meilensteine"].append(row)
    return out


def overview(make_client, key, per_ms: int, projects: list) -> dict:
    """Alle Projekte parallel (höchstens 5 gleichzeitig); ein kaputtes Projekt verhindert die anderen nicht."""
    def one(p):
        try:
            return cached(key, (p["id"], per_ms), lambda: project_overview(make_client(), p, per_ms)), None
        except GitLabError as e:
            return None, {"pfad": p.get("path_with_namespace"), "meldung": str(e)}
    with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
        res = list(ex.map(one, projects))
    rows = [r for r, _ in res if r]
    rows.sort(key=lambda r: r.get("letzte_aktivitaet") or "", reverse=True)
    g = make_client()
    return {"stand": dt.datetime.now(g.tz).isoformat(timespec="seconds"), "projekte": rows, "fehler": [e for _, e in res if e]}
