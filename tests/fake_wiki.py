"""Winziges BookStack im Speicher, nur für Tests."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAGES = {1: {"id": 1, "book_id": 7, "chapter_id": 3, "name": "Vertretungsplan", "slug": "vertretungsplan", "book_slug": "ghb-a-z",
             "markdown": "", "html": "<p>Der <b>Vertretungsplan</b> hängt im Lehrerzimmer.</p>", "updated_at": "2026-11-01T10:00:00Z", "draft": False}}
CHAPTERS = {3: {"id": 3, "book_id": 7, "name": "V"}}
NEXT = [10]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def out(self, code, obj=None):
        data = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        if self.headers.get("Authorization") != "Token tid:tsecret":
            return self.out(401, {"error": {"message": "No authorization token found"}})
        u = urlparse(self.path)
        p, m, q = u.path, self.command, parse_qs(u.query)
        if p == "/api/books":
            return self.out(200, {"data": [{"id": 7, "name": "GHB A-Z", "description": "Alles von A bis Z"}], "total": 1})
        if p == "/api/books/7":
            return self.out(200, {"id": 7, "name": "GHB A-Z", "contents": [
                {"type": "chapter", "id": c["id"], "name": c["name"],
                 "pages": [{"id": x["id"], "name": x["name"], "draft": False} for x in PAGES.values() if x.get("chapter_id") == c["id"]]}
                for c in CHAPTERS.values()] + [{"type": "page", "id": x["id"], "name": x["name"], "draft": False}
                                               for x in PAGES.values() if not x.get("chapter_id")]})
        if p == "/api/search":
            term = q.get("query", [""])[0].lower()
            return self.out(200, {"data": [{"type": "page", "id": x["id"], "name": x["name"], "url": "https://wiki/x",
                                            "preview_html": {"content": "<p>Treffer zu <strong>%s</strong></p>" % term}}
                                           for x in PAGES.values() if term in (x["name"] + x["markdown"] + x["html"]).lower()]})
        if p == "/api/chapters" and m == "POST":
            NEXT[0] += 1
            CHAPTERS[NEXT[0]] = {"id": NEXT[0], "book_id": body["book_id"], "name": body["name"]}
            return self.out(200, CHAPTERS[NEXT[0]])
        if p == "/api/pages" and m == "POST":
            if not body.get("book_id") and not body.get("chapter_id"):
                return self.out(422, {"error": {"message": "The given data was invalid.", "validation": {"book_id": ["required"]}}})
            NEXT[0] += 1
            PAGES[NEXT[0]] = {"id": NEXT[0], "book_id": body.get("book_id") or 7, "chapter_id": body.get("chapter_id") or 0, "name": body["name"],
                              "slug": "s%d" % NEXT[0], "book_slug": "ghb-a-z", "markdown": body.get("markdown", ""),
                              "html": "<p>%s</p>" % body.get("markdown", ""), "updated_at": "2026-11-19T11:00:00Z", "draft": False}
            return self.out(200, PAGES[NEXT[0]])
        mm = re.fullmatch(r"/api/pages/(\d+)", p)
        if mm:
            pid = int(mm[1])
            if pid not in PAGES:
                return self.out(404, {"error": {"message": "not found"}})
            if m == "DELETE":
                del PAGES[pid]
                return self.out(204)
            if m == "PUT":
                x = PAGES[pid]
                if "name" in body:
                    x["name"] = body["name"]
                if "markdown" in body:
                    x["markdown"], x["html"] = body["markdown"] or "", "<p>%s</p>" % (body["markdown"] or "")
                elif "html" in body:
                    x["markdown"], x["html"] = "", body["html"]
            return self.out(200, PAGES[pid])
        self.out(404, {"error": {"message": "not found"}})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


def start(port=8769):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
