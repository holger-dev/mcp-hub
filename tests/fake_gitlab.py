"""Winziges GitLab (api/v4: Projekte, Meilensteine, Issues, Labels, Kommentare) im Speicher, nur für Tests."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

TOKEN, ADMIN_TOKEN, READ_TOKEN = "glpat-test", "glpat-admin", "glpat-readonly"
BASE = "https://git.example.de"
PROJECTS = {
    12: {"id": 12, "path_with_namespace": "holger/knipskarte", "name": "Knipskarte", "description": "App", "archived": False,
         "last_activity_at": "2026-12-19T21:14:03.000Z", "member": True},
    13: {"id": 13, "path_with_namespace": "holger/nextcook", "name": "NextCook", "description": "", "archived": False,
         "last_activity_at": "2026-12-10T08:00:00.000Z", "member": True},
    14: {"id": 14, "path_with_namespace": "holger/alt", "name": "Alt", "description": "", "archived": True,
         "last_activity_at": "2026-01-01T08:00:00.000Z", "member": True},
    15: {"id": 15, "path_with_namespace": "holger/geheim", "name": "Geheim", "description": "", "archived": False,
         "last_activity_at": "2026-12-20T08:00:00.000Z", "member": False},
}
for _p in PROJECTS.values():
    _p["web_url"] = f"{BASE}/{_p['path_with_namespace']}"
MILESTONES = {
    5: {"id": 5, "iid": 2, "project_id": 12, "title": "Beta im TestFlight", "description": "Erste Beta", "start_date": "2026-12-01",
        "due_date": "2027-01-15", "state": "active"},
    6: {"id": 6, "iid": 3, "project_id": 12, "title": "Release", "description": "", "start_date": None, "due_date": None, "state": "active"},
    7: {"id": 7, "iid": 1, "project_id": 12, "title": "Prototyp", "description": "", "start_date": None, "due_date": "2026-11-01", "state": "closed"},
}
LABELS = {12: [{"id": 1, "name": "feature", "color": "#1f75cb", "description": ""}, {"id": 2, "name": "bug", "color": "#dc143c", "description": "Fehler"}],
          13: []}
ISSUES = {}          # (pid, iid) -> issue
NOTES = {}           # (pid, iid) -> [note]
USERS = {"holger": 1, "claude-hub": 7}
NEXT = [100]
HITS = {"429": 0, "statistics": 0}
FAIL = set()         # Projekt-IDs, deren Abfragen mit 500 scheitern
RATE_LIMIT_ONCE = [False]


def _issue(pid, iid, title, ms=None, state="opened", labels=(), due=None):
    ISSUES[(pid, iid)] = {"id": 1000 + iid, "iid": iid, "project_id": pid, "title": title, "description": f"Text {iid}", "state": state,
                          "labels": list(labels), "milestone": ms, "due_date": due, "assignees": [],
                          "created_at": "2026-12-01T10:00:00.000Z", "updated_at": f"2026-12-{10 + iid % 10:02d}T10:00:00.000Z",
                          "web_url": f"{PROJECTS[pid]['web_url']}/-/issues/{iid}"}
    NOTES[(pid, iid)] = []


_issue(12, 40, "Kamera-Zugriff", 5, labels=["feature"], due="2027-01-10")
_issue(12, 41, "Absturz beim Start", 5, labels=["bug"])
_issue(12, 42, "Login mit Apple", 5, labels=["feature"])
_issue(12, 43, "Icon", 5, state="closed")
_issue(12, 44, "Datenschutz", 5, state="closed")
_issue(12, 45, "Store-Texte", 6)
_issue(12, 46, "Idee: Widget")
_issue(12, 47, "Idee: Uhr")
for _n in range(48, 60):                                   # genug für mehrere Seiten
    _issue(12, _n, f"Kleinkram {_n}", state="closed")
NOTES[(12, 42)] = [{"id": 1, "body": "Systemnotiz", "system": True, "author": {"username": "holger"}, "created_at": "2026-12-02T10:00:00.000Z"},
                   {"id": 2, "body": "Bitte mit Sign in with Apple", "system": False, "author": {"username": "holger"},
                    "created_at": "2026-12-03T10:00:00.000Z"}]


def ms_out(m):
    return dict(m, web_url=f"{PROJECTS[m['project_id']]['web_url']}/-/milestones/{m['iid']}")


def issue_out(i):
    ms = MILESTONES.get(i["milestone"]) if i["milestone"] else None
    return dict(i, milestone=ms_out(ms) if ms else None)


def matches(i, q):
    st = q.get("state", "all")
    if st != "all" and i["state"] != st:
        return False
    m = q.get("milestone")
    if m == "None" and i["milestone"]:
        return False
    if m and m != "None" and (not i["milestone"] or MILESTONES[i["milestone"]]["title"] != m):
        return False
    if q.get("labels") and not set(q["labels"].split(",")) <= set(i["labels"]):
        return False
    if q.get("search") and q["search"].lower() not in (i["title"] + i["description"]).lower():
        return False
    return True


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def out(self, code, obj=None, headers=None):
        data = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def page(self, rows, q):
        per, page = int(q.get("per_page", 20)), int(q.get("page", 1))
        chunk = rows[(page - 1) * per:page * per]
        return self.out(200, chunk, {"x-next-page": str(page + 1) if page * per < len(rows) else ""})

    def handle_any(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        tok = self.headers.get("PRIVATE-TOKEN")
        if tok not in (TOKEN, ADMIN_TOKEN, READ_TOKEN):
            return self.out(401, {"message": "401 Unauthorized"})
        p = u.path
        assert p.startswith("/api/v4"), p
        p = p[len("/api/v4"):]
        m = self.command
        if RATE_LIMIT_ONCE[0]:
            RATE_LIMIT_ONCE[0] = False
            HITS["429"] += 1
            return self.out(429, {"message": "Retry later"}, {"Retry-After": "0"})
        if p == "/user":
            return self.out(200, {"id": 7, "username": "chef" if tok == ADMIN_TOKEN else "claude-hub", "is_admin": tok == ADMIN_TOKEN})
        if p == "/personal_access_tokens/self":
            return self.out(200, {"name": "mcp-hub", "scopes": ["read_api"] if tok == READ_TOKEN else ["api"], "expires_at": "2027-12-20"})
        if p == "/users":
            uid = USERS.get(q.get("username"))
            return self.out(200, [{"id": uid, "username": q["username"]}] if uid else [])
        if p == "/projects":
            rows = [x for x in PROJECTS.values() if x["member"] and not (q.get("archived") == "false" and x["archived"])]
            rows.sort(key=lambda x: x["last_activity_at"], reverse=True)
            return self.page([{k: v for k, v in x.items() if k != "member"} for x in rows], q)
        mm = re.fullmatch(r"/projects/([^/]+)(/.*)?", p)
        if not mm:
            return self.out(404, {"message": "404 Not Found"})
        key, rest = unquote(mm[1]), mm[2] or ""
        proj = PROJECTS.get(int(key)) if key.isdigit() else next((x for x in PROJECTS.values() if x["path_with_namespace"] == key), None)
        if not proj or not proj["member"]:
            return self.out(404, {"message": "404 Project Not Found"})
        pid = proj["id"]
        if pid in FAIL:
            return self.out(500, {"message": "kaputt"})
        if rest == "/issues_statistics":
            HITS["statistics"] += 1
            rows = [i for (pp, _), i in ISSUES.items() if pp == pid and matches(i, dict(q, state="all"))]
            return self.out(200, {"statistics": {"counts": {"all": len(rows), "closed": sum(i["state"] == "closed" for i in rows),
                                                            "opened": sum(i["state"] == "opened" for i in rows)}}})
        if rest == "/milestones" and m == "GET":
            rows = [ms_out(x) for x in MILESTONES.values() if x["project_id"] == pid and q.get("state", x["state"]) == x["state"]]
            return self.page(rows, q)
        if rest == "/milestones" and m == "POST":
            NEXT[0] += 1
            MILESTONES[NEXT[0]] = {"id": NEXT[0], "iid": NEXT[0], "project_id": pid, "title": body["title"], "description": body.get("description", ""),
                                   "start_date": body.get("start_date"), "due_date": body.get("due_date"), "state": "active"}
            return self.out(201, ms_out(MILESTONES[NEXT[0]]))
        r = re.fullmatch(r"/milestones/(\d+)", rest)
        if r:
            x = MILESTONES.get(int(r[1]))
            if not x or x["project_id"] != pid:
                return self.out(404, {"message": "404 Milestone Not Found"})
            if m == "PUT":
                for k in ("title", "description", "start_date", "due_date"):
                    if k in body:
                        x[k] = body[k] or None if k != "description" else body[k]
                if body.get("state_event"):
                    x["state"] = "closed" if body["state_event"] == "close" else "active"
            if m == "DELETE":
                raise AssertionError("Der Hub darf nichts löschen")
            return self.out(200, ms_out(x))
        if rest == "/labels" and m == "GET":
            return self.page(LABELS.get(pid, []), q)
        if rest == "/labels" and m == "POST":
            NEXT[0] += 1
            LABELS.setdefault(pid, []).append({"id": NEXT[0], "name": body["name"], "color": body["color"], "description": body.get("description", "")})
            return self.out(201, LABELS[pid][-1])
        if rest == "/issues" and m == "GET":
            rows = [i for (pp, _), i in ISSUES.items() if pp == pid and matches(i, dict(q, state=q.get("state", "all")))]
            if q.get("order_by") == "due_date":
                rows.sort(key=lambda i: (i["due_date"] is None, i["due_date"] or "", -i["iid"]))
            else:
                rows.sort(key=lambda i: i["updated_at"], reverse=True)
            return self.page([issue_out(i) for i in rows], q)
        if rest == "/issues" and m == "POST":
            iid = max(ii for (pp, ii) in ISSUES if pp == pid) + 1 if any(pp == pid for pp, _ in ISSUES) else 1
            _issue(pid, iid, body["title"], body.get("milestone_id"), labels=[l for l in body.get("labels", "").split(",") if l],
                   due=body.get("due_date"))
            ISSUES[(pid, iid)].update(description=body.get("description", ""),
                                      assignees=[{"id": a, "username": next(k for k, v in USERS.items() if v == a)} for a in body.get("assignee_ids", [])])
            return self.out(201, issue_out(ISSUES[(pid, iid)]))
        r = re.fullmatch(r"/issues/(\d+)(/notes)?", rest)
        if r:
            i = ISSUES.get((pid, int(r[1])))
            if not i:
                return self.out(404, {"message": "404 Issue Not Found"})
            if r[2]:
                if m == "POST":
                    NEXT[0] += 1
                    NOTES[(pid, i["iid"])].append({"id": NEXT[0], "body": body["body"], "system": False, "author": {"username": "claude-hub"},
                                                   "created_at": "2026-12-20T19:50:00.000Z"})
                    return self.out(201, NOTES[(pid, i["iid"])][-1])
                rows = sorted(NOTES[(pid, i["iid"])], key=lambda x: x["created_at"], reverse=q.get("sort") == "desc")
                return self.page(rows, q)
            if m == "PUT":
                if tok == READ_TOKEN:
                    return self.out(403, {"message": "403 Forbidden"})
                for k in ("title", "description", "due_date"):
                    if k in body:
                        i[k] = body[k] if k != "due_date" else (body[k] or None)
                if "milestone_id" in body:
                    i["milestone"] = body["milestone_id"] or None
                if "labels" in body:
                    i["labels"] = [l for l in body["labels"].split(",") if l]
                for l in (body.get("add_labels") or "").split(","):
                    if l and l not in i["labels"]:
                        i["labels"].append(l)
                for l in (body.get("remove_labels") or "").split(","):
                    if l in i["labels"]:
                        i["labels"].remove(l)
                if "assignee_ids" in body:
                    i["assignees"] = [{"id": a, "username": next(k for k, v in USERS.items() if v == a)} for a in body["assignee_ids"] if a]
                if body.get("state_event"):
                    i["state"] = "closed" if body["state_event"] == "close" else "opened"
            if m == "DELETE":
                raise AssertionError("Der Hub darf nichts löschen")
            return self.out(200, issue_out(i))
        return self.out(404, {"message": "404 Not Found"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


def start(port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
