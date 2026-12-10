"""School Planner und NextLedger im Speicher, nur für Tests. Wird vom Test-Nextcloud-Server mitbenutzt."""
import copy
import json
import re
from urllib.parse import parse_qs, urlparse

NEXT = [500]
COURSES = [
    {"id": 1, "name": "Informatik 8a", "publishedUrl": "https://kurse.example.de/1/", "lessons": [
        {"id": 11, "courseId": 1, "lessonDate": "2020-01-10", "lessonSlot": 3, "title": "Variablen", "goal": "Variablen anlegen können",
         "description": "Einstieg mit Kisten-Modell", "reflection": "Lief gut, Zuweisung nochmal üben", "items": [
             {"id": 111, "lessonId": 11, "title": "Einstieg", "description": "Kisten an der Tafel", "teacherNote": "Nur 5 Minuten",
              "published": True, "isCurrent": False, "sortOrder": 0, "attachments": [{"id": 1, "fileName": "ab1.pdf"}]},
             {"id": 112, "lessonId": 11, "title": "Übung", "description": "Aufgaben 1-3", "teacherNote": "", "published": False,
              "isCurrent": False, "sortOrder": 1, "attachments": []}]},
        {"id": 12, "courseId": 1, "lessonDate": "2099-01-10", "lessonSlot": 2, "title": "Schleifen", "goal": "", "description": "",
         "reflection": "", "items": []}]},
    {"id": 2, "name": "Informatik 8b", "publishedUrl": None, "lessons": []},
]
UPLOADS = []
PUBLISHED = []          # (Kurs, freigegebene Elemente) je Neuveröffentlichung
PUBLISH_FAILS = [False]
CSRF_BLOCK = [False]          # True: Schreib- und Bootstrap-Routen lehnen ab, nur /v1/sync geht
L = {"customers": [{"id": 1, "company": "Beispiel GmbH", "contactName": "Jana Beispiel", "email": "j@example.de", "city": "Berlin"}],
     "cases": [{"id": 5, "customerId": 1, "name": "Relaunch", "description": "", "isArchived": False}],
     "years": [{"id": 3, "name": "Wirtschaftsjahr 2026", "isActive": True}],
     "incomes": [{"id": 1, "name": "RE-1", "amountCents": 119000, "bookedAt": 1790000000, "status": "paid"}],
     "expenses": [{"id": 1, "name": "Hosting", "amountCents": 2380, "bookedAt": 1790000000}],
     "invoices": [{"id": 9, "caseId": 5, "customerId": 1, "number": "RE-2026-001", "status": "open", "invoiceType": "standard",
                   "issueDate": 1790000000, "dueDate": 1791000000, "subtotalCents": 100000, "taxCents": 19000, "totalCents": 119000,
                   "taxRateBp": 1900, "isSmallBusiness": False, "greetingText": "Hallo", "extraText": None, "footerText": None}],
     "offers": [], "items": {"invoices": {9: [{"name": "Konzept", "description": "", "quantity": 1, "unitPriceCents": 100000, "totalCents": 100000}]}, "offers": {}},
     "tax": {"vatRateBp": 1900, "isSmallBusiness": False}}


def find_lesson(lid):
    for c in COURSES:
        for l in c["lessons"]:
            if l["id"] == lid:
                return c, l
    return None, None


def find_item(iid):
    for c in COURSES:
        for l in c["lessons"]:
            for it in l["items"]:
                if it["id"] == iid:
                    return l, it
    return None, None


def handle(h, rawbody):
    u = urlparse(h.path)
    path, m, q = u.path, h.command, parse_qs(u.query)
    if not h.headers.get("Authorization"):
        return h.out(401, {"message": "auth"})
    if h.headers.get("Cookie"):
        return h.out(412, {"message": "Cookies sollten nicht mitkommen"})
    try:
        body = json.loads(rawbody) if rawbody and rawbody[:1] in b"{[" else {}
    except ValueError:
        body = {}
    if "/apps/cookbook/api" in path or "/apps/familytable/api" in path:
        import fake_kitchen
        if "/apps/cookbook/api" in path:
            return fake_kitchen.cookbook(h, path.split("/apps/cookbook/api", 1)[1], m, body)
        return fake_kitchen.familytable(h, path.split("/apps/familytable/api", 1)[1], m,
                                        {k: v for k, v in q.items()}, body)
    if "/apps/schoolplanner/api" in path:
        return planner(h, path.split("/apps/schoolplanner/api", 1)[1], m, q, body, rawbody)
    return ledger(h, path.split("/apps/nextledger/api", 1)[1], m, q, body, rawbody)


def planner(h, p, m, q, body, rawbody):
    if p == "/v1/sync":
        a, b = q["from"][0], q["to"][0]
        out = copy.deepcopy(COURSES)
        for c in out:
            c["lessons"] = [l for l in c["lessons"] if a <= l["lessonDate"] <= b]
            for l in c["lessons"]:
                l.pop("reflection", None)
        return h.out(200, {"apiVersion": 1, "courses": out})
    if h.headers.get("OCS-APIRequest") != "true" or CSRF_BLOCK[0]:
        return h.out(412, {"message": "CSRF check failed"})
    if p == "/bootstrap":
        return h.out(200, {"courses": COURSES, "settings": {}})
    mm = re.fullmatch(r"/courses/(\d+)/publish", p)
    if mm and m == "POST":
        course = next(c for c in COURSES if c["id"] == int(mm[1]))
        if PUBLISH_FAILS[0]:
            return h.out(500, {"message": "SFTP-Host fehlt."})
        PUBLISHED.append((course["id"], sorted(i["id"] for l in course["lessons"] for i in l["items"] if i["published"])))
        course["publishedUrl"] = f"https://kurse.example.de/{course['id']}/"
        return h.out(200, {"ok": True, "publicUrl": course["publishedUrl"]})
    mm = re.fullmatch(r"/courses/(\d+)/(lessons|copy-lesson)", p)
    if mm and m == "POST":
        course = next(c for c in COURSES if c["id"] == int(mm[1]))
        NEXT[0] += 1
        if mm[2] == "copy-lesson":
            _, src = find_lesson(body["sourceLessonId"])
            new = copy.deepcopy(src)
            new.update(id=NEXT[0], courseId=course["id"])
            for it in new["items"]:
                NEXT[0] += 1
                it.update(id=NEXT[0], lessonId=new["id"])
        else:
            new = {"id": NEXT[0], "courseId": course["id"], "lessonDate": body["lessonDate"], "lessonSlot": body["lessonSlot"],
                   "title": body.get("title") or "Neue Stunde", "goal": body.get("goal", ""), "description": body.get("description", ""),
                   "reflection": "", "items": []}
        course["lessons"].append(new)
        return h.out(201, new)
    mm = re.fullmatch(r"/lessons/(\d+)(/items)?", p)
    if mm:
        c, l = find_lesson(int(mm[1]))
        if l is None:
            return h.out(404, {"message": "nope"})
        if mm[2] and m == "POST":
            NEXT[0] += 1
            it = {"id": NEXT[0], "lessonId": l["id"], "title": body.get("title") or "Neues Element", "description": body.get("description", ""),
                  "teacherNote": body.get("teacherNote", ""), "published": bool(body.get("published")), "isCurrent": False,
                  "sortOrder": body.get("sortOrder", len(l["items"])), "attachments": []}
            l["items"].append(it)
            return h.out(201, it)
        if m == "PUT":
            l.update({k: body[k] for k in ("lessonDate", "lessonSlot", "title", "goal", "description", "reflection") if k in body})
            return h.out(200, l)
        if m == "DELETE":
            c["lessons"].remove(l)
            return h.out(200, {"ok": True})
    mm = re.fullmatch(r"/items/(\d+)(/move|/attachments)?", p)
    if mm:
        l, it = find_item(int(mm[1]))
        if it is None:
            return h.out(404, {"message": "nope"})
        if mm[2] == "/move":
            _, target = find_lesson(body["targetLessonId"])
            l["items"].remove(it)
            it["lessonId"] = target["id"]
            target["items"].append(it)
            return h.out(200, it)
        if mm[2] == "/attachments":
            name = re.search(rb'filename="([^"]+)"', rawbody)[1].decode()
            UPLOADS.append((it["id"], name, rawbody))
            it["attachments"].append({"id": len(UPLOADS), "fileName": name})
            return h.out(201, {"id": len(UPLOADS), "fileName": name})
        if m == "PUT":
            it.update({k: body[k] for k in ("title", "description", "teacherNote", "published", "sortOrder") if k in body})
            return h.out(200, it)
        if m == "DELETE":
            l["items"].remove(it)
            return h.out(200, {"ok": True})
    return h.out(404, {"message": "nope"})


def ledger(h, p, m, q, body, rawbody):
    def new(table, row):
        NEXT[0] += 1
        row["id"] = NEXT[0]
        L[table].append(row)
        return h.out(200, row)
    if p == "/settings/tax":
        return h.out(200, L["tax"])
    if p == "/fiscal-years":
        return h.out(200, L["years"])
    mm = re.fullmatch(r"/fiscal-years/(\d+)/(incomes|expenses)", p)
    if mm:
        return h.out(200, L[mm[2]]) if m == "GET" else new(mm[2], dict(body))
    mm = re.fullmatch(r"/(customers|cases)(?:/(\d+))?", p)
    if mm:
        if m == "GET":
            return h.out(200, L[mm[1]])
        if m == "POST":
            return new(mm[1], dict(body))
        L[mm[1]][:] = [r for r in L[mm[1]] if r["id"] != int(mm[2])]
        return h.out(200, {"status": "ok"})
    mm = re.fullmatch(r"/(incomes|expenses)/(\d+)(/attachment)?", p)
    if mm:
        if mm[3]:
            UPLOADS.append(("expense", int(mm[2]), rawbody))
            return h.out(200, {"status": "ok"})
        L[mm[1]][:] = [r for r in L[mm[1]] if r["id"] != int(mm[2])]
        return h.out(200, {"status": "ok"})
    mm = re.fullmatch(r"/(invoices|offers)(?:/(\d+))?(/items|/pdf)?", p)
    if mm:
        table, did = mm[1], int(mm[2]) if mm[2] else None
        if did is None:
            if m == "GET":
                return h.out(200, L[table])
            if body.get("caseId") is None:
                return h.out(400, {"message": "Vorgang erforderlich."})
            NEXT[0] += 1
            doc = dict(body, id=NEXT[0], number=("RE" if table == "invoices" else "AN") + "-2026-%03d" % (len(L[table]) + 2))
            L[table].append(doc)
            return h.out(200, doc)
        doc = next((d for d in L[table] if d["id"] == did), None)
        if doc is None:
            return h.out(404, {"message": "nicht gefunden"})
        if mm[3] == "/items":
            if m == "GET":
                return h.out(200, L["items"][table].get(did, []))
            L["items"][table].setdefault(did, []).append(dict(body))
            return h.out(200, body)
        if mm[3] == "/pdf":
            data = b"%PDF-1.4 fake " + doc["number"].encode()
            h.send_response(200); h.send_header("Content-Type", "application/pdf"); h.send_header("Content-Length", str(len(data)))
            h.end_headers(); h.wfile.write(data)
            return None
        if m == "PUT":      # wie NextLedger: alle Felder werden ersetzt, Fehlendes wird leer
            keep = {"id": doc["id"]}
            doc.clear(); doc.update(keep); doc.update(body)
            return h.out(200, doc)
        return h.out(200, doc)
    return h.out(404, {"message": "nope"})
