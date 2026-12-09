"""Winziger CalDAV/CardDAV-Server im Speicher, nur für Tests."""
import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STORE = {}  # Pfad -> Text
AUTH = "Basic " + base64.b64encode(b"u:geheim").decode()
MS = '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="urn:ietf:params:xml:ns:carddav">%s</d:multistatus>'


def resp(href, props):
    return f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body="", ctype="application/xml", headers=None):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)).decode()

    def _auth(self):
        if self.headers.get("Authorization") != AUTH:
            self._body()
            self._send(401, "")
            return False
        return True

    def do_PROPFIND(self):
        if not self._auth():
            return
        body, p = self._body(), self.path
        RW = "<d:current-user-privilege-set><d:privilege><d:read/></d:privilege><d:privilege><d:write/></d:privilege></d:current-user-privilege-set>"
        RO = "<d:current-user-privilege-set><d:privilege><d:read/></d:privilege></d:current-user-privilege-set>"
        CAL = '<d:resourcetype><d:collection/><c:calendar/></d:resourcetype><c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
        if p == "/dav/":
            return self._send(207, MS % resp(p, "<d:resourcetype><d:collection/></d:resourcetype><d:current-user-principal><d:href>/dav/principals/u/</d:href></d:current-user-principal>"))
        if p == "/dav/principals/u/":
            return self._send(207, MS % resp(p, "<c:calendar-home-set><d:href>/dav/cal/u/</d:href></c:calendar-home-set><a:addressbook-home-set><d:href>/dav/card/u/</d:href></a:addressbook-home-set>"
                                                "<d:group-membership><d:href>/dav/principals/kuk/</d:href><d:href>/dav/principals/weg/</d:href></d:group-membership>"))
        if p == "/dav/principals/kuk/":
            return self._send(207, MS % resp(p, "<d:displayname>Kollegium</d:displayname><c:calendar-home-set><d:href>/dav/cal/kuk/</d:href></c:calendar-home-set>"))
        if p == "/dav/cal/u/":
            return self._send(207, MS % (resp(p, "<d:resourcetype><d:collection/></d:resourcetype>") + resp("/dav/cal/u/privat/", CAL + "<d:displayname>Privat</d:displayname>" + RW)))
        if p == "/dav/cal/kuk/":
            return self._send(207, MS % resp("/dav/cal/kuk/termine/", CAL + "<d:displayname>Termine</d:displayname>" + RO))
        if p == "/dav/cal/extern/direkt/":
            return self._send(207, MS % resp(p, CAL + "<d:displayname>Direkt</d:displayname><d:current-user-principal><d:href>/dav/principals/u/</d:href></d:current-user-principal>" + RO))
        if p == "/dav/card/u/":
            return self._send(207, MS % (resp("/dav/card/u/contacts/", "<d:resourcetype><d:collection/><a:addressbook/></d:resourcetype><d:displayname>Kontakte</d:displayname>") + resp("/dav/card/u/alt/", "<d:resourcetype><d:collection/><a:addressbook/></d:resourcetype><d:displayname>Alt</d:displayname>")))
        self._send(404)

    def do_REPORT(self):
        if not self._auth():
            return
        self._body()
        tag = "c:calendar-data" if "/cal/" in self.path else "a:address-data"
        items = "".join(resp(k, f'<d:getetag>"{hash(v) & 0xffff}"</d:getetag><{tag}>{v.replace("&", "&amp;").replace("<", "&lt;")}</{tag}>')
                        for k, v in STORE.items() if k.startswith(self.path))
        self._send(207, MS % items)

    def do_GET(self):
        if not self._auth():
            return
        if self.path in STORE:
            return self._send(200, STORE[self.path], "text/plain", {"ETag": f'"{hash(STORE[self.path]) & 0xffff}"'})
        self._send(404)

    def do_PUT(self):
        if not self._auth():
            return
        body = self._body()
        if self.headers.get("If-None-Match") == "*" and self.path in STORE:
            return self._send(412)
        im = self.headers.get("If-Match")
        if im and self.path in STORE and im != f'"{hash(STORE[self.path]) & 0xffff}"':
            return self._send(412)
        STORE[self.path] = body
        self._send(201)

    def do_DELETE(self):
        if not self._auth():
            return
        STORE.pop(self.path, None)
        self._send(204)


def start(port=8766):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
