"""Winziger Nextcloud-Deck-Server im Speicher, nur für Tests."""
import datetime
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, quote

STACKS = {10: {"id": 10, "title": "Offen", "boardId": 1, "order": 0}, 11: {"id": 11, "title": "Erledigt", "boardId": 1, "order": 1}}
CARDS, COMMENTS, NEXT = {}, {}, [100]
LABELS = [{"id": 5, "title": "Wichtig", "color": "ff0000"}]
BOARDS = {1: {"id": 1, "title": "Next Deck", "owner": {"uid": "mia"}, "archived": False, "deletedAt": 0, "color": "0082c9",
              "permissions": {"PERMISSION_EDIT": True}, "labels": LABELS}}
CROSS_MOVE = [True]          # False: Deck lässt keinen Board-Wechsel zu (dann greift die Kopie)


def all_labels():
    return [l for b in BOARDS.values() for l in b["labels"]]
API = "/index.php/apps/deck/api/v1.0"
FILES = {"/notiz.txt": b"Hallo aus der Cloud", "/Dokumente/Vertrag 2026.txt": b"Vertragstext", "/Claude/intern.txt": b"nur hier"}
DIRS = {"/", "/Dokumente", "/Claude"}
SHARES, UPLOADS = [], []
FROOT = "/remote.php/dav/files/mia"
MSX = '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">%s</d:multistatus>'


def frow(path):
    href = FROOT + quote(path) + ("/" if path in DIRS and path != "/" else "")
    if path in DIRS:
        inner = "<d:resourcetype><d:collection/></d:resourcetype><oc:size>0</oc:size>"
    else:
        inner = "<d:resourcetype/><d:getcontentlength>%d</d:getcontentlength><d:getcontenttype>text/plain</d:getcontenttype>" % len(FILES[path])
    return ("<d:response><d:href>%s</d:href><d:propstat><d:prop>%s<d:getlastmodified>Wed, 18 Nov 2026 10:00:00 GMT</d:getlastmodified>"
            "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>") % (href, inner)


def as_deck_stores(value):
    """Wie Deck: die Uhrzeit der Angabe wird ohne Umrechnung gespeichert und später als UTC ausgegeben."""
    if not value:
        return None
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None).isoformat() + "+00:00"


def view(c):
    return dict({k: v for k, v in c.items() if not k.startswith("_")}, labels=[l for l in all_labels() if l["id"] in c["_labels"]],
                assignedUsers=[{"participant": {"uid": u}} for u in c["_users"]], commentsCount=len(COMMENTS.get(c["id"], [])))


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

    def raw(self, code, text="", headers=None):
        data = text.encode() if isinstance(text, str) else text
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def files_api(self, rawbody):
        """Dateien über WebDAV, Freigabe an Deck-Karten und Anhang-Upload."""
        if not self.headers.get("Authorization"):
            return self.raw(401)
        p, m = unquote(self.path), self.command
        if p.startswith("/ocs/v2.php/apps/files_sharing"):
            form = parse_qs(rawbody.decode())
            if "nolink" in form["path"][0]:
                return self.raw(403, '{"ocs":{"meta":{"message":"sharing disabled"}}}')
            SHARES.append((form["path"][0], form["shareType"][0], form["shareWith"][0]))
            return self.raw(200, '{"ocs":{"meta":{"status":"ok"},"data":{}}}')
        if "/attachments" in p:
            UPLOADS.append(rawbody)
            return self.raw(200, "{}")
        if p == "/remote.php/dav/" and m == "PROPFIND":
            return self.raw(207, MSX % "<d:response><d:href>/remote.php/dav/</d:href><d:propstat><d:prop><d:current-user-principal>"
                            "<d:href>/remote.php/dav/principals/users/mia/</d:href></d:current-user-principal></d:prop>"
                            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")
        if p == "/remote.php/dav/" and m == "SEARCH":
            term = re.search(r"<d:literal>%(.*?)%</d:literal>", rawbody.decode())[1].lower()
            scope = re.search(r"<d:href>/files/mia(.*?)</d:href>", rawbody.decode())[1] or "/"
            hits = [k for k in list(FILES) + list(DIRS) if term in k.rsplit("/", 1)[-1].lower() and k.startswith(scope.rstrip("/") + "/")]
            return self.raw(207, MSX % "".join(frow(k) for k in sorted(hits)))
        if not p.startswith(FROOT):
            return self.raw(404)
        path = p[len(FROOT):].rstrip("/") or "/"
        if m == "PROPFIND":
            if path not in FILES and path not in DIRS:
                return self.raw(404)
            rows = [path]
            if self.headers.get("Depth") == "1" and path in DIRS:
                pre = path.rstrip("/") + "/"
                rows += [k for k in sorted(list(FILES) + list(DIRS)) if k != path and k.startswith(pre) and "/" not in k[len(pre):]]
            return self.raw(207, MSX % "".join(frow(k) for k in rows))
        if m == "GET":
            return self.raw(200, FILES[path], {"Content-Type": "text/plain"}) if path in FILES else self.raw(404)
        if m == "PUT":
            if path.rsplit("/", 1)[0] not in DIRS and path.rsplit("/", 1)[0] != "":
                return self.raw(409)
            new = path not in FILES
            FILES[path] = rawbody
            return self.raw(201 if new else 204)
        if m == "MKCOL":
            DIRS.add(path)
            return self.raw(201)
        if m == "DELETE":
            if path in FILES:
                del FILES[path]
            elif path in DIRS:
                DIRS.discard(path)
                for k in [k for k in FILES if k.startswith(path + "/")]:
                    del FILES[k]
            else:
                return self.raw(404)
            return self.raw(204)
        if m in ("MOVE", "COPY"):
            dest = unquote(self.headers["Destination"].split("8768", 1)[1])[len(FROOT):].rstrip("/")
            if dest in FILES or dest in DIRS:
                return self.raw(412)
            if path not in FILES:
                return self.raw(404)
            FILES[dest] = FILES[path]
            if m == "MOVE":
                del FILES[path]
            return self.raw(201)
        return self.raw(405)

    def handle_any(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        rawbody = self.rfile.read(n) if n else b""
        if self.path.startswith("/helpdesk/"):
            import fake_ost
            return fake_ost.handle(self, rawbody)
        if any(f"/apps/{a}/api" in self.path for a in ("schoolplanner", "nextledger", "cookbook", "familytable")):
            import fake_apps
            return fake_apps.handle(self, rawbody)
        if self.path.startswith(("/remote.php/dav", "/ocs/v2.php/apps/files_sharing")) or "/attachments" in self.path:
            return self.files_api(rawbody)
        body = json.loads(rawbody or b"{}") if n else {}
        if self.headers.get("OCS-APIRequest") != "true" or not self.headers.get("Authorization"):
            return self.out(401, {"message": "auth"})
        p, m = self.path, self.command
        if p.startswith("/ocs/v2.php/apps/deck/api/v1.0/cards/"):
            cid = int(p.split("/")[-2])
            if m == "POST":
                COMMENTS.setdefault(cid, []).append({"actorId": "mia", "message": body["message"], "creationDateTime": "2026-11-18T20:00:00+00:00"})
            return self.out(200, {"ocs": {"meta": {"status": "ok"}, "data": COMMENTS.get(cid, [])}})
        p = p[len(API):]
        if p == "/boards" and m == "GET":
            return self.out(200, list(BOARDS.values()))
        if p == "/boards" and m == "POST":
            NEXT[0] += 1
            BOARDS[NEXT[0]] = {"id": NEXT[0], "title": body["title"], "owner": {"uid": "mia"}, "archived": False, "deletedAt": 0,
                               "color": body["color"], "permissions": {"PERMISSION_EDIT": True}, "labels": []}
            return self.out(200, BOARDS[NEXT[0]])
        mb = re.fullmatch(r"/boards/(\d+)(/.*)?", p)
        if not mb or int(mb[1]) not in BOARDS:
            return self.out(404, {"message": "nope"})
        bid, rest, board = int(mb[1]), mb[2] or "", BOARDS[int(mb[1])]
        if rest == "" and m == "GET":
            return self.out(200, board)
        if rest == "" and m == "PUT":
            if not body.get("title") or not body.get("color") or "archived" not in body:
                return self.out(400, {"message": "title, color and archived required"})
            board.update({k: body[k] for k in ("title", "color", "archived")})
            return self.out(200, board)
        ml = re.fullmatch(r"/labels(?:/(\d+))?", rest)
        if ml and m == "POST" and not ml[1]:
            NEXT[0] += 1
            board["labels"].append({"id": NEXT[0], "title": body["title"], "color": body["color"]})
            return self.out(200, board["labels"][-1])
        if ml and m == "PUT" and ml[1]:
            lab = next((l for l in board["labels"] if l["id"] == int(ml[1])), None)
            if not lab:
                return self.out(404, {"message": "nope"})
            lab.update(title=body["title"], color=body["color"])
            return self.out(200, lab)
        if rest == "/stacks" and m == "GET":
            return self.out(200, [dict(s, cards=[view(c) for c in CARDS.values() if c["stackId"] == s["id"]])
                                  for s in STACKS.values() if s["boardId"] == bid])
        if rest == "/stacks" and m == "POST":
            NEXT[0] += 1
            STACKS[NEXT[0]] = {"id": NEXT[0], "title": body["title"], "boardId": bid, "order": body.get("order", 0)}
            return self.out(200, STACKS[NEXT[0]])
        mm = re.fullmatch(r"/stacks/(\d+)/cards(?:/(\d+))?(?:/(\w+))?", rest)
        if not mm or int(mm[1]) not in STACKS:
            return self.out(404, {"message": "nope"})
        sid, cid, action = int(mm[1]), int(mm[2]) if mm[2] else None, mm[3]
        if cid is None and m == "POST":
            NEXT[0] += 1
            CARDS[NEXT[0]] = {"id": NEXT[0], "stackId": sid, "title": body["title"], "description": body.get("description", ""),
                              "type": "plain", "owner": {"uid": "mia"}, "order": body.get("order", 0), "duedate": as_deck_stores(body.get("duedate")),
                              "archived": False, "done": None, "_labels": set(), "_users": set()}
            return self.out(200, {k: v for k, v in CARDS[NEXT[0]].items() if not k.startswith("_")})
        c = CARDS.get(cid)
        moving = c is not None and c["stackId"] != sid and m == "PUT" and action in (None, "reorder")
        if not c or (c["stackId"] != sid and not moving):
            return self.out(404, {"message": "nope"})
        if moving and STACKS[c["stackId"]]["boardId"] != STACKS[sid]["boardId"] and not CROSS_MOVE[0]:
            return self.out(400, {"message": "cannot move card to another board"})
        if moving and action is None:
            c["stackId"] = sid                                  # Stapel aus der Adresse
        if m == "GET":
            return self.out(200, {k: v for k, v in view(c).items() if not k.startswith("_")})
        if m == "DELETE":
            del CARDS[cid]
            return self.out(200, {})
        if action == "reorder":
            c["stackId"], c["order"] = sid, body["order"]     # wie Deck: der Stapel aus der Adresse zählt
        elif action in ("assignLabel", "removeLabel"):
            (c["_labels"].add if action == "assignLabel" else c["_labels"].discard)(body["labelId"])
        elif action in ("assignUser", "unassignUser"):
            (c["_users"].add if action == "assignUser" else c["_users"].discard)(body["userId"])
        else:
            if not body.get("title") or not body.get("owner"):
                return self.out(400, {"message": "title and owner required"})
            if isinstance(body.get("done"), bool):
                return self.out(500, {"message": "done must be a datetime"})
            for k in ("description", "done"):                     # wie Deck: Weggelassenes wird geleert
                c[k] = body.get(k)
            c["duedate"] = as_deck_stores(body.get("duedate"))
            c.update({k: body[k] for k in ("title", "archived", "order") if k in body})
        return self.out(200, {k: v for k, v in view(c).items() if not k.startswith("_")})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_PROPFIND = do_MKCOL = do_MOVE = do_COPY = do_SEARCH = handle_any


def start(port=8768):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
