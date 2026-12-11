"""Winziges WordPress (REST wp/v2) im Speicher, nur für Tests."""
import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

USERS = {"claude": ("abcd efgh ijkl mnop", ["author"]), "chef": ("admin pass word 1234", ["administrator"])}
CATS = [{"id": 1, "name": "Allgemein", "slug": "allgemein", "count": 2}, {"id": 4, "name": "Schule &amp; IT", "slug": "schule-it", "count": 1}]
TAGS = [{"id": 9, "name": "Python", "slug": "python", "count": 1}]
POSTS = {
    10: {"id": 10, "status": "publish", "author": 1, "title": "Hallo Welt", "content": "<!-- wp:paragraph -->\n<p>Erster <b>Beitrag</b>.</p>\n<!-- /wp:paragraph -->",
         "excerpt": "", "categories": [1], "tags": [], "featured_media": 0, "date": "2026-11-01T10:00:00", "modified": "2026-11-01T10:00:00"},
    11: {"id": 11, "status": "draft", "author": 2, "title": "Mein Entwurf", "content": "<p>Text</p>", "excerpt": "", "categories": [1],
         "tags": [9], "featured_media": 0, "date": "2026-12-01T09:00:00", "modified": "2026-12-02T09:00:00"},
}
MEDIA = {}
NEXT = [100]
LOG = []


def post_out(p, ctx):
    out = dict(p, title={"rendered": p["title"]}, content={"rendered": p["content"] + "\n"}, excerpt={"rendered": p["excerpt"]},
               link=f"https://blog.example.de/?p={p['id']}")
    if ctx == "edit":
        out["title"]["raw"], out["content"]["raw"], out["excerpt"]["raw"] = p["title"], p["content"], p["excerpt"]
    return out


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

    def handle_any(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        auth = self.headers.get("Authorization", "")
        try:
            user, pw = base64.b64decode(auth[6:]).decode().split(":", 1) if auth.startswith("Basic ") else ("", "")
        except Exception:
            user, pw = "", ""
        if user not in USERS or pw != USERS[user][0].replace(" ", ""):
            return self.out(401, {"code": "incorrect_password", "message": "Das Passwort ist falsch."})
        u = urlparse(self.path)
        p, m, q = u.path, self.command, {k: v[0] for k, v in parse_qs(u.query).items()}
        if not p.startswith("/wp-json/wp/v2"):
            return self.out(404, {"code": "rest_no_route"})
        p = p[len("/wp-json/wp/v2"):]
        LOG.append((m, p, q))
        body = json.loads(raw) if raw and self.headers.get("Content-Type", "").startswith("application/json") else {}
        if p == "/users/me":
            return self.out(200, {"id": 2, "name": user, "roles": USERS[user][1]})
        if p in ("/categories", "/tags"):
            rows = CATS if p == "/categories" else TAGS
            if q.get("include"):
                ids = {int(x) for x in q["include"].split(",")}
                rows = [t for t in rows if t["id"] in ids]
            return self.out(200, rows, {"X-WP-Total": str(len(rows)), "X-WP-TotalPages": "1"})
        if p == "/posts" and m == "GET":
            st = q.get("status", "publish").split(",")
            rows = [x for x in POSTS.values() if x["status"] in st]
            if q.get("search"):
                rows = [x for x in rows if q["search"].lower() in (x["title"] + x["content"]).lower()]
            if q.get("categories"):
                rows = [x for x in rows if set(map(int, q["categories"].split(","))) & set(x["categories"])]
            rows.sort(key=lambda x: x["date"], reverse=True)
            return self.out(200, [post_out(x, q.get("context")) for x in rows], {"X-WP-Total": str(len(rows)), "X-WP-TotalPages": "1"})
        if p == "/posts" and m == "POST":
            NEXT[0] += 1
            x = {"id": NEXT[0], "status": body.get("status", "draft"), "author": 2, "title": body.get("title", ""), "content": body.get("content", ""),
                 "excerpt": body.get("excerpt", ""), "categories": body.get("categories", [1]), "tags": body.get("tags", []),
                 "featured_media": body.get("featured_media", 0), "date": "2026-12-11T12:00:00", "modified": "2026-12-11T12:00:00"}
            POSTS[x["id"]] = x
            return self.out(201, post_out(x, "edit"))
        mm = re.fullmatch(r"/posts/(\d+)", p)
        if mm:
            x = POSTS.get(int(mm[1]))
            if not x:
                return self.out(404, {"code": "rest_post_invalid_id", "message": "Ungültige Beitrags-ID."})
            if q.get("context") == "edit" and x["author"] != 2:
                return self.out(403, {"code": "rest_forbidden_context", "message": "Du darfst diesen Beitrag nicht bearbeiten."})
            if m == "GET":
                return self.out(200, post_out(x, q.get("context")))
            if m == "DELETE":
                x["status"] = "trash"
                return self.out(200, post_out(x, "edit"))
            if x["author"] != 2:
                return self.out(403, {"code": "rest_cannot_edit", "message": "Du darfst diesen Beitrag nicht bearbeiten."})
            x.update({k: v for k, v in body.items() if k in ("title", "content", "excerpt", "categories", "tags", "featured_media", "status", "date")})
            return self.out(200, post_out(x, "edit"))
        if p == "/media" and m == "POST":
            NEXT[0] += 1
            name = re.search(r'filename="([^"]+)"', self.headers.get("Content-Disposition", ""))[1]
            MEDIA[NEXT[0]] = {"id": NEXT[0], "name": name, "type": self.headers.get("Content-Type"), "data": raw, "alt_text": ""}
            return self.out(201, {"id": NEXT[0], "source_url": f"https://blog.example.de/wp-content/uploads/{name}"})
        mm = re.fullmatch(r"/media/(\d+)", p)
        if mm:
            md = MEDIA.get(int(mm[1]))
            if not md:
                return self.out(404, {"code": "rest_post_invalid_id"})
            if m == "DELETE":
                if q.get("force") != "true":
                    return self.out(501, {"code": "rest_trash_not_supported"})
                del MEDIA[md["id"]]
                return self.out(200, {"deleted": True})
            md.update({k: v for k, v in body.items() if k in ("alt_text", "title", "caption")})
            return self.out(200, {"id": md["id"], "source_url": f"https://blog.example.de/wp-content/uploads/{md['name']}"})
        return self.out(404, {"code": "rest_no_route", "message": "Keine Route."})

    do_GET = do_POST = do_DELETE = handle_any


def start(port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
