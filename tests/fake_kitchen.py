"""Kochbuch (Cookbook) und Familytable im Speicher, nur für Tests."""
import datetime as dt
import json
import re
from urllib.parse import unquote

NEXT = [1000]
RECIPES = {
    "85": {"id": "85", "name": "Spaghetti Bolognese", "recipeCategory": "Pasta", "keywords": "nudeln,  Klassiker ,kinder",
           "recipeYield": 4, "prepTime": "PT0H15M", "cookTime": "PT1H0M", "totalTime": None, "description": "",
           "url": "https://example.org/bolo", "image": "https://example.org/bolo.jpg", "tool": [],
           "recipeIngredient": ["500g Spaghetti", "400 g Hackfleisch", "1 Dose Tomaten"],
           "recipeInstructions": [{"@type": "HowToStep", "text": "Hack anbraten"}, "Tomaten dazu, köcheln"],
           "dateModified": "2026-11-01T10:00:00+0000", "nutrition": {}},
    "86": {"id": "86", "name": "Pfannkuchen", "recipeCategory": "suess", "keywords": "", "recipeYield": 2,
           "prepTime": None, "cookTime": "PT0H20M", "totalTime": None, "description": "", "url": "", "image": "",
           "tool": [], "recipeIngredient": ["1 l Milch", "3 Eier"], "recipeInstructions": ["Teig rühren", "Ausbacken"],
           "dateModified": "2026-10-01T10:00:00+0000", "nutrition": {}},
}
SAVED = []      # jedes gespeicherte Rezept, wie es ankam


def stub(r):
    return {"id": r["id"], "recipe_id": int(r["id"]), "name": r["name"], "keywords": r.get("keywords") or "",
            "dateCreated": "2026-01-01", "dateModified": r.get("dateModified"), "imageUrl": "/img"}


def cookbook(h, p, m, body):
    if p == "/v1/recipes" and m == "GET":
        return h.out(200, [stub(r) for r in RECIPES.values()])
    if p == "/v1/recipes" and m == "POST":
        if not body.get("name"):
            return h.out(422, {"msg": "No recipe name was given."})
        if any(r["name"] == body["name"] for r in RECIPES.values()):
            return h.out(409, {"msg": "Another recipe with that name already exists"})
        NEXT[0] += 1
        r = dict(body, id=str(NEXT[0]))
        RECIPES[r["id"]] = r; SAVED.append(dict(body))
        return h.out(200, NEXT[0])
    mm = re.fullmatch(r"/v1/recipes/(\d+)", p)
    if mm:
        r = RECIPES.get(mm[1])
        if not r:
            return h.out(404, {"msg": "Recipe not found."})
        if m == "GET":
            return h.out(200, dict(r, imageUrl="/full", printImage=True))
        if m == "PUT":
            if any(k in body for k in ("imageUrl", "printImage", "imagePlaceholderUrl")):
                return h.out(422, {"msg": "Anzeigefelder dürfen nicht zurückkommen (Test)"})
            if body.get("id") != mm[1]:
                return h.out(422, {"msg": "id fehlt"})
            if body.get("image") != r.get("image"):
                return h.out(422, {"msg": "Bild wurde verändert (Test)"})
            RECIPES[mm[1]] = dict(body); SAVED.append(dict(body))
            return h.out(200, int(mm[1]))
        if m == "DELETE":
            del RECIPES[mm[1]]
            return h.out(200, f"Recipe {mm[1]} deleted successfully")
    if p.startswith("/v1/search/"):
        q = unquote(p[len("/v1/search/"):]).lower()
        return h.out(200, [stub(r) for r in RECIPES.values() if q in r["name"].lower() or q in (r.get("keywords") or "").lower()])
    if p.startswith("/v1/category/") and m == "GET":
        c = unquote(p[len("/v1/category/"):])
        return h.out(200, [stub(r) for r in RECIPES.values() if (r.get("recipeCategory") or "_") == c])
    if p.startswith("/v1/category/") and m == "PUT":
        c = unquote(p[len("/v1/category/"):])
        for r in RECIPES.values():
            if r.get("recipeCategory") == c:
                r["recipeCategory"] = body["name"]
        return h.out(200, body["name"])
    if p == "/v1/categories":
        cats = {}
        for r in RECIPES.values():
            cats[r.get("recipeCategory") or ""] = cats.get(r.get("recipeCategory") or "", 0) + 1
        return h.out(200, [{"name": "*", "recipe_count": len(RECIPES)}] + [{"name": k, "recipe_count": v} for k, v in cats.items()])
    if p == "/v1/keywords":
        kw = {}
        for r in RECIPES.values():
            for k in (r.get("keywords") or "").split(","):
                if k.strip():
                    kw[k.strip()] = kw.get(k.strip(), 0) + 1
        return h.out(200, [{"name": k, "recipe_count": v} for k, v in kw.items()])
    if p == "/v1/import" and m == "POST":
        NEXT[0] += 1
        r = {"id": str(NEXT[0]), "name": "Linsensuppe", "recipeCategory": "", "keywords": "", "recipeYield": 4,
             "recipeIngredient": ["200 g Linsen"], "recipeInstructions": ["Kochen"], "url": body["url"], "image": "", "tool": []}
        RECIPES[r["id"]] = r
        return h.out(200, r)
    return h.out(404, {"msg": "nope"})


# ---------------- Familytable ----------------
MEMBERS = [{"uid": "alex", "displayName": "Alex", "isParent": True, "isOwner": True, "nickname": None},
           {"uid": "anna", "displayName": "Anna", "isParent": True, "isOwner": False, "nickname": None},
           {"uid": "lena", "displayName": "Lena", "isParent": False, "isOwner": False, "nickname": "Fuchs"}]
FAM = {"id": 1, "name": "Familie Muster", "groupId": None, "ownerUid": "alex", "isParent": True, "isOwner": True,
       "meals": ["Mittagessen", "Abendessen"], "voteDeadline": {"weekday": 5, "time": "18:00"}, "timezone": "Europe/Berlin",
       "shoppingDeadline": None, "shoppingOpen": True, "shoppingDay": {"weekday": 6, "time": "10:00"}}
PROPOSALS = {}      # id -> {id,date,meal,title,recipeId,voters:set}
DECISIONS = {}      # (date, meal) -> decision
ITEMS = {}          # id -> item
CLIENT_IDS = {}
SYNCED = []


def family_out():
    return dict(FAM, members=MEMBERS, counts={"open": 0, "done": 0, "suggestions": 0, "badge": 0},
                cookbook={"ownerUid": "anna", "ownerDisplayName": "Anna", "isMine": False, "folder": None})


def week_of(value):
    if value:
        y, w = value.split("-W")
        return dt.date.fromisocalendar(int(y), int(w), 1)
    t = dt.date.today()
    return t - dt.timedelta(days=t.weekday())


def wk(d):
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def prop_out(pr):
    voters = [{"uid": u, "displayName": u.capitalize()} for u in sorted(pr["voters"])]
    return {"id": pr["id"], "date": pr["date"], "meal": pr["meal"], "title": pr["title"], "recipeId": pr.get("recipeId"),
            "votes": len(voters), "voters": voters, "myVote": "alex" in pr["voters"], "canDelete": True,
            "createdBy": "alex", "isLeader": False}


def plan(week):
    start = week_of(week)
    days = []
    for i in range(7):
        d = (start + dt.timedelta(days=i)).isoformat()
        meals = []
        for mi, name in enumerate(FAM["meals"]):
            props = sorted((prop_out(p) for p in PROPOSALS.values() if p["date"] == d and p["meal"] == mi), key=lambda x: (-x["votes"], x["id"]))
            if props and props[0]["votes"]:
                props[0]["isLeader"] = True
            meals.append({"index": mi, "name": name, "decision": DECISIONS.get((d, mi)), "proposals": props})
        days.append({"date": d, "weekday": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][i],
                     "isToday": d == dt.date.today().isoformat(), "canPropose": True, "meals": meals})
    return {"week": wk(start), "start": start.isoformat(), "end": (start + dt.timedelta(days=6)).isoformat(),
            "previousWeek": wk(start - dt.timedelta(days=7)), "nextWeek": wk(start + dt.timedelta(days=7)),
            "voteDeadline": "x", "votingOpen": True, "canEdit": True, "canPropose": True, "canDecide": True,
            "phase": "voting", "stats": {"slots": 14, "decided": len(DECISIONS)}, "shoppingSync": {"pending": False}, "days": days}


def decide_from(body):
    if body.get("proposalId"):
        pr = PROPOSALS[int(body["proposalId"])]
        key, title, rid, pid = (pr["date"], pr["meal"]), pr["title"], pr.get("recipeId"), pr["id"]
    else:
        key = (body["date"], int(body["meal"]))
        rid = body.get("recipeId")
        title = body.get("title") or (RECIPES.get(str(rid), {}).get("name") if rid else "")
        pid = None
    NEXT[0] += 1
    DECISIONS[key] = {"id": NEXT[0], "date": key[0], "meal": key[1], "title": title, "recipeId": rid, "proposalId": pid,
                      "onShoppingList": False if rid else None}
    return DECISIONS[key]


def item_out(it):
    q, hv = it.get("quantity"), it.get("haveQuantity")
    open_q = None if q is None else q - (hv or 0)
    fmt = lambda v: "" if v is None else (f"{v:g} {it.get('unit') or ''}".strip())
    return dict(it, openQuantity=open_q, done=it["status"] == "done",
                display={"open": fmt(open_q), "quantity": fmt(q), "have": fmt(hv)})


def familytable(h, p, m, q, body):
    if p == "/v1/families":
        return h.out(200, [family_out()])
    mm = re.fullmatch(r"/v1/families/(\d+)(/.*)?", p)
    if not mm or mm[1] != "1":
        return h.out(404, {"error": "Familie nicht gefunden"})
    rest = mm[2] or ""
    if rest == "" and m == "GET":
        return h.out(200, family_out())
    if rest == "" and m == "PUT":
        for k, v in body.items():
            if k == "voteWeekday": FAM["voteDeadline"]["weekday"] = v
            elif k == "voteTime": FAM["voteDeadline"]["time"] = v
            elif k == "shoppingWeekday": FAM["shoppingDay"] = None if v is None else {"weekday": v, "time": (FAM["shoppingDay"] or {}).get("time", "10:00")}
            elif k == "shoppingTime" and FAM["shoppingDay"]: FAM["shoppingDay"]["time"] = v
            else: FAM[k] = v
        return h.out(200, family_out())
    if rest == "/plan":
        return h.out(200, plan((q.get("week") or [None])[0]))
    if rest == "/proposals" and m == "POST":
        title = body.get("title") or (RECIPES.get(str(body.get("recipeId")), {}).get("name") if body.get("recipeId") else "")
        for pr in PROPOSALS.values():
            if pr["date"] == body["date"] and pr["meal"] == body["meal"] and (pr["title"].lower() == title.lower() or (body.get("recipeId") and pr.get("recipeId") == body.get("recipeId"))):
                pr["voters"].add("alex")
                return h.out(201, {"proposal": prop_out(pr), "merged": True})
        NEXT[0] += 1
        pr = {"id": NEXT[0], "date": body["date"], "meal": body["meal"], "title": title, "recipeId": body.get("recipeId"), "voters": {"alex"}}
        PROPOSALS[pr["id"]] = pr
        return h.out(201, prop_out(pr))
    mm = re.fullmatch(r"/proposals/(\d+)(/vote)?", rest)
    if mm:
        pr = PROPOSALS.get(int(mm[1]))
        if not pr:
            return h.out(404, {"error": "Vorschlag nicht gefunden"})
        if not mm[2]:
            del PROPOSALS[pr["id"]]
            return h.out(200, {"deleted": True})
        uid = (body or {}).get("uid") or "alex"
        (pr["voters"].add if m == "POST" else pr["voters"].discard)(uid)
        return h.out(200, prop_out(pr))
    if rest == "/decisions" and m == "POST":
        return h.out(200, {"decision": decide_from(body), "suggestionsAdded": 0})
    mm = re.fullmatch(r"/decisions/(\d{4}-\d{2}-\d{2})/(\d+)", rest)
    if mm and m == "DELETE":
        DECISIONS.pop((mm[1], int(mm[2])), None)
        return h.out(200, {"deleted": True})
    if rest == "/plan/decide-leaders":
        made = []
        for d in plan(body.get("week"))["days"]:
            for ml in d["meals"]:
                if not ml["decision"] and ml["proposals"] and ml["proposals"][0]["votes"]:
                    made.append(decide_from({"proposalId": ml["proposals"][0]["id"]}))
        return h.out(200, {"decided": len(made), "decisions": made})
    if rest == "/cookbook/search":
        qq = (q.get("q") or [""])[0].lower()
        return h.out(200, [{"id": r["id"], "name": r["name"], "url": "u"} for r in RECIPES.values() if qq in r["name"].lower()])
    mm = re.fullmatch(r"/cookbook/recipes/(\d+)", rest)
    if mm:
        r = RECIPES[mm[1]]
        return h.out(200, {"id": r["id"], "name": r["name"], "ingredients": r["recipeIngredient"], "yield": r.get("recipeYield")})
    if rest == "/shopping":
        items = [item_out(i) for i in ITEMS.values() if i["status"] != "suggested"]
        return h.out(200, {"deadline": FAM["shoppingDeadline"], "open": True, "canAdd": True,
                           "items": sorted(items, key=lambda i: (i["done"], i["id"])),
                           "suggestions": [item_out(i) for i in ITEMS.values() if i["status"] == "suggested"],
                           "planSync": {"pending": False}, "counts": {"open": sum(not i["done"] for i in items)}})
    if rest == "/shopping/items" and m == "POST":
        if body.get("clientId") in CLIENT_IDS:
            return h.out(201, item_out(ITEMS[CLIENT_IDS[body["clientId"]]]))
        name, qty, unit = body["name"], body.get("quantity"), body.get("unit")
        if body.get("parse", True) and qty is None:
            mt = re.match(r"([\d.,]+)\s*(g|kg|l|ml)?\s+(.+)", name)
            if mt:
                qty, unit, name = float(mt[1].replace(",", ".")), mt[2], mt[3]
        if body.get("merge", True):
            for it in ITEMS.values():
                if it["status"] == "open" and it["name"].lower() == name.lower() and it.get("unit") == unit:
                    it["quantity"] = (it.get("quantity") or 0) + (qty or 0)
                    if body.get("note"):
                        it["note"] = " · ".join(x for x in (it.get("note"), body["note"]) if x)
                    return h.out(201, dict(item_out(it), merged=True))
        NEXT[0] += 1
        it = {"id": NEXT[0], "name": name, "quantity": qty, "unit": unit, "haveQuantity": body.get("haveQuantity"),
              "note": body.get("note"), "status": "open", "fromPlan": False, "source": None, "icon": ""}
        ITEMS[it["id"]] = it
        if body.get("clientId"):
            CLIENT_IDS[body["clientId"]] = it["id"]
        return h.out(201, item_out(it))
    mm = re.fullmatch(r"/shopping/items/(\d+)", rest)
    if mm:
        it = ITEMS.get(int(mm[1]))
        if not it:
            return h.out(404, {"error": "Artikel nicht gefunden"})
        if m == "DELETE":
            del ITEMS[it["id"]]
            return h.out(200, {"deleted": True})
        for k, v in body.items():
            if k == "done":
                it["status"] = "done" if v else "open"
            else:
                it[k] = v
        if it.get("quantity") is not None and (it.get("haveQuantity") or 0) >= it["quantity"]:
            if it["status"] == "suggested":
                del ITEMS[it["id"]]
                return h.out(200, {"id": it["id"], "status": "removed", "removed": True})
            if "done" not in body:
                it["status"] = "done"
        return h.out(200, item_out(it))
    if rest == "/shopping/clear-done":
        gone = [i for i, it in ITEMS.items() if it["status"] == "done"]
        for i in gone:
            del ITEMS[i]
        return h.out(200, {"deleted": len(gone)})
    if rest == "/shopping/sync":
        SYNCED.append(body)
        added = 0
        for dec in DECISIONS.values():
            if dec.get("recipeId") and not dec["onShoppingList"]:
                for line in RECIPES[str(dec["recipeId"])]["recipeIngredient"]:
                    NEXT[0] += 1
                    ITEMS[NEXT[0]] = {"id": NEXT[0], "name": line, "quantity": None, "unit": None, "haveQuantity": None,
                                      "note": None, "status": "suggested", "fromPlan": True, "source": dec["title"], "icon": ""}
                    added += 1
                dec["onShoppingList"] = True
        return h.out(200, {"added": added, "removed": 0, "dishes": 1})
    mm = re.fullmatch(r"/shopping/suggestions/(\d+)/(accept|dismiss)", rest)
    if mm:
        it = ITEMS[int(mm[1])]
        if mm[2] == "dismiss":
            del ITEMS[it["id"]]
            return h.out(200, {"removed": True})
        it["status"] = "open"
        if body and body.get("haveQuantity") is not None:
            it["haveQuantity"] = body["haveQuantity"]
        return h.out(200, {"item": item_out(it), "removed": False, "merged": False})
    if rest == "/shopping/suggestions/accept-all":
        n = 0
        for it in ITEMS.values():
            if it["status"] == "suggested":
                it["status"] = "open"; n += 1
        return h.out(200, {"accepted": n})
    if rest == "/shopping/deadline":
        FAM["shoppingDeadline"] = body.get("deadline")
        return h.out(200, {"deadline": FAM["shoppingDeadline"]})
    return h.out(404, {"error": "nope"})
