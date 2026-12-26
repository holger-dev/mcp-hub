"""Zweistufige Aktionen (Vorschau -> Freigabe) und Rückgängig."""
import json
import time

from . import blog, config, crypto, db, dav, deck, files, gitlab, mail, ncapps, osticket, wiki


class ActionError(Exception):
    pass


def create(kind: str, service: str, params: dict, preview: str) -> dict:
    web = db.confirm_in_web()
    aid = crypto.new_token(9)
    db.x("INSERT INTO pending(id,user_id,ts,kind,service,params,preview,web) VALUES(?,?,?,?,?,?,?,?)",
         (aid, db.uid(), time.time(), kind, service, crypto.enc(json.dumps(params)), preview, 1 if web else 0))
    if web:
        how = (f"Noch NICHT ausgeführt. Die Freigabe ist nur in der Weboberfläche möglich: {config.BASE_URL}/ "
               "Bitte den Nutzer, sie dort zu erteilen.")
    else:
        how = ("Noch NICHT ausgeführt. Zeige dem Nutzer diese Vorschau und rufe action_confirm erst auf, "
               "wenn er ausdrücklich zugestimmt hat.")
    return {"status": "wartet_auf_freigabe", "action_id": aid, "preview": preview, "hinweis": how}


def expire() -> None:
    """Markiert Freigaben als abgelaufen, deren Frist vorbei ist, damit sie aus den Listen verschwinden."""
    now = time.time()
    db.x("UPDATE pending SET status='abgelaufen' WHERE status='offen' AND "
         "((web=0 AND ts < ?) OR (web=1 AND ts < ?))", (now - config.PENDING_TTL_CHAT, now - config.PENDING_TTL_WEB))


def _load(aid: str):
    row = db.one("SELECT * FROM pending WHERE id=? AND user_id=?", (aid, db.uid()))   # fremde Freigaben gibt es nicht
    if not row:
        raise ActionError("Unbekannte Aktion.")
    if row["status"] != "offen":
        raise ActionError(f"Aktion ist bereits {row['status']}.")
    ttl = config.PENDING_TTL_WEB if row["web"] else config.PENDING_TTL_CHAT
    if time.time() - row["ts"] > ttl:
        db.x("UPDATE pending SET status='abgelaufen' WHERE id=?", (aid,))
        raise ActionError("Aktion ist abgelaufen. Bitte neu anstoßen.")
    return row


def cancel(aid: str) -> str:
    _load(aid)
    db.x("UPDATE pending SET status='abgebrochen' WHERE id=?", (aid,))
    return "Aktion abgebrochen."


def execute(aid: str, via: str) -> dict:
    row = _load(aid)
    if row["web"] and via != "web":
        raise ActionError(f"Freigabe nur in der Weboberfläche möglich: {config.BASE_URL}/")
    svc = db.service(row["service"])
    if not svc:
        raise ActionError("Der Dienst existiert nicht mehr.")
    params = json.loads(crypto.dec(row["params"]))
    kind = row["kind"]
    need = "send" if kind in ("mail_send", "osticket_reply", "blog_publish", "blog_live", "newsletter_schedule", "newsletter_unschedule") else "organize"
    if not svc.perms[need]:
        raise ActionError(f"Dem Dienst '{svc.name}' fehlt das Recht '{need}'.")
    if kind == "mail_send":
        sent = db.one("SELECT COUNT(*) c FROM audit WHERE tool='mail_send' AND ok=1 AND summary LIKE '[%' AND user_id=? AND ts > ?", (db.uid(), time.time() - 3600))["c"]
        if sent >= config.SEND_LIMIT_PER_HOUR:
            raise ActionError(f"Sendegrenze erreicht ({config.SEND_LIMIT_PER_HOUR} Mails pro Stunde). Bitte später erneut versuchen.")
    if kind == "osticket_reply":
        sent = db.one("SELECT COUNT(*) c FROM audit WHERE tool='osticket_reply' AND ok=1 AND summary LIKE '[%' AND user_id=? AND ts > ?", (db.uid(), time.time() - 3600))["c"]
        if sent >= config.TICKET_REPLY_LIMIT_PER_HOUR:
            raise ActionError(f"Grenze erreicht ({config.TICKET_REPLY_LIMIT_PER_HOUR} Ticket-Antworten pro Stunde). Bitte später erneut versuchen.")
    # Erst als ausgeführt markieren: eine Aktion läuft nie zweimal, auch nicht nach einem Fehler.
    db.x("UPDATE pending SET status='ausgeführt' WHERE id=?", (aid,))
    try:
        result, undo = RUN[kind](svc, params)
    except Exception as e:
        db.x("UPDATE pending SET status='fehlgeschlagen' WHERE id=?", (aid,))
        db.audit(kind, svc.name, f"FEHLER: {e}", ok=False)
        raise
    log_id = db.audit(kind, svc.name, f"[{via}] {row['preview'][:300]}", undo=undo)
    result["log_id"] = log_id
    result["rueckgaengig_moeglich"] = bool(undo)
    return result


def files_client(svc) -> files.Files:
    if svc.kind != "dav" or not svc.cfg.get("base_url"):
        raise ActionError(f"Der Dienst '{svc.name}' ist keine Nextcloud. Dateien gibt es nur bei Nextcloud-Diensten.")
    if not svc.cfg.get("files"):
        raise ActionError(f"Der Dateizugriff ist beim Dienst '{svc.name}' nicht eingeschaltet. "
                          "Der Nutzer kann ihn in der Weboberfläche einschalten.")
    return files.Files(svc.cfg["base_url"], svc.cfg["username"], svc.password, svc.cfg.get("files_root") or "")


def cloud_files(cloud) -> list:
    """cloud: {service, paths} -> Liste aus (Dateiname, Typ, Inhalt) aus der Nextcloud."""
    if not cloud or not cloud.get("paths"):
        return []
    src = db.service(cloud.get("service"))
    if not src or not src.perms["read"]:
        raise ActionError("Der Nextcloud-Dienst für die Anhänge fehlt oder darf nicht gelesen werden.")
    f = files_client(src)
    return [f.read(p) for p in cloud["paths"]]


def gather_attachments(svc, attach_from, files, cloud=None) -> list:
    """attach_from: {folder, uid} einer vorhandenen Mail; files: [{filename, mime_type, content_base64}];
    cloud: {service, paths} für Dateien aus der Nextcloud."""
    import base64
    out = cloud_files(cloud)
    if attach_from:
        with mail.Imap(svc.cfg, svc.password) as m:
            out += m.attachments(attach_from["folder"], attach_from["uid"])
    for f in files or []:
        try:
            data = base64.b64decode(f["content_base64"], validate=True)
        except Exception:
            raise ActionError(f"Anhang '{f.get('filename', '?')}' ist nicht gültig kodiert.") from None
        out.append((f.get("filename") or "anhang", f.get("mime_type") or "application/octet-stream", data))
    return out


def _send(svc, p):
    reply = None
    if p.get("reply"):
        with mail.Imap(svc.cfg, svc.password) as m:
            orig = m.read(p["reply"]["folder"], p["reply"]["uid"], max_chars=8000)
        reply = {"message_id": orig["message_id"], "references": orig["references"]}
        if p["reply"].get("quote"):
            reply["quote"] = orig["text"]
            reply["intro"] = f"Am {orig['date']} schrieb {orig['from']}:"
    msg = mail.build_message(svc.cfg, p["to"], p.get("cc"), p.get("bcc"), p.get("subject", ""), p.get("body", ""),
                             reply, gather_attachments(svc, p.get("attach_from"), p.get("files"), p.get("cloud")))
    mail.send(svc.cfg, svc.password, msg)
    note = ""
    if svc.cfg.get("save_sent", True):
        try:
            with mail.Imap(svc.cfg, svc.password) as m:
                m.append(m.special("sent"), msg.as_bytes(), "(\\Seen)")
        except Exception as e:
            note = f" (Kopie im Gesendet-Ordner konnte nicht abgelegt werden: {e})"
    return {"status": "gesendet" + note}, None


def _move(svc, p):
    with mail.Imap(svc.cfg, svc.password) as m:
        target = p.get("target") or m.special("trash")
        new = m.move(p["folder"], p["uids"], target)
    undo = {"kind": "mail_move", "service": svc.name, "folder": target, "uids": new, "target": p["folder"]} if new else None
    return {"status": "verschoben", "anzahl": len(p["uids"]), "ziel": target}, undo


def _dav_delete(svc, p):
    d = dav.Dav(svc.cfg["username"], svc.password)
    base = svc.cfg["caldav_url"] if p["dkind"] == "cal" else svc.cfg["carddav_url"]
    ctype = "text/calendar" if p["dkind"] == "cal" else "text/vcard"
    saved = []
    for url in p["urls"]:
        d.owned(base, p["dkind"], url)
        body, _ = d.get(url)
        d.delete(url)
        saved.append({"url": url, "body": body, "ctype": ctype})
    return {"status": "gelöscht", "anzahl": len(saved)}, {"kind": "dav_put", "service": svc.name,
                                                           "dkind": p["dkind"], "items": saved}


def _contacts_copy(svc, p):
    src = db.service(p["src_service"])
    if not src or not src.perms["read"]:
        raise ActionError("Quelldienst fehlt oder darf nicht gelesen werden.")
    s = dav.Dav(src.cfg["username"], src.password)
    d = dav.Dav(svc.cfg["username"], svc.password)
    s.pick(src.cfg["carddav_url"], "card", p["src_book"])
    d.pick(svc.cfg["carddav_url"], "card", p["dst_book"])
    cards = s.cards(p["src_book"])
    if p.get("urls"):
        cards = [c for c in cards if c["url"] in set(p["urls"])]
    existing = d.cards(p["dst_book"])
    have_uid = {c["card"].get("UID") for c in existing}
    have_key = set()
    for c in existing:
        sm = dav.contact_summary(c["card"])
        for e in sm["emails"] or [""]:
            have_key.add((sm["name"].lower(), e.lower()))
    created, skipped, failed, groups = [], 0, [], 0
    for c in cards:
        sm = dav.contact_summary(c["card"])
        if sm["is_group"]:
            groups += 1
            continue
        dup = sm["uid"] in have_uid or (p.get("dedupe", True) and any(
            (sm["name"].lower(), e.lower()) in have_key for e in (sm["emails"] or [""])))
        if dup:
            skipped += 1
            continue
        uid = sm["uid"] or dav.uuid.uuid4().hex
        url = p["dst_book"] + "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in uid) + ".vcf"
        try:
            d.put(url, c["raw"], "text/vcard", create=True)
            created.append(url)
            # Auch Dubletten innerhalb der Quelle erkennen: das eben Kopierte gilt ab jetzt als vorhanden.
            have_uid.add(sm["uid"])
            for e in sm["emails"] or [""]:
                have_key.add((sm["name"].lower(), e.lower()))
        except Exception as e:
            failed.append(f"{sm['name']}: {e}")
    undo = {"kind": "dav_delete", "service": svc.name, "dkind": "card", "urls": created} if created else None
    return {"status": "kopiert", "neu": len(created), "uebersprungen_weil_vorhanden": skipped,
            "gruppen_ausgelassen": groups, "fehler": failed[:20]}, undo


def deck_client(svc) -> deck.Deck:
    if svc.kind != "dav" or not svc.cfg.get("base_url"):
        raise ActionError(f"Der Dienst '{svc.name}' ist keine Nextcloud. Deck gibt es nur bei Nextcloud-Diensten.")
    if not svc.cfg.get("deck", True):
        raise ActionError(f"Deck ist beim Dienst '{svc.name}' abgeschaltet. Der Nutzer kann es in der Weboberfläche einschalten.")
    return deck.Deck(svc.cfg["base_url"], svc.cfg["username"], svc.password)


def _deck_delete(svc, p):
    deck_client(svc).delete_card(p["board"], p["stack"], p["card"])
    return {"status": "gelöscht", "hinweis": "Deck behält gelöschte Karten eine Zeit lang; wiederherstellen lässt sie "
            "sich in der Deck-Oberfläche über die gelöschten Elemente des Boards."}, None


def gitlab_client(svc) -> gitlab.GitLab:
    if svc.kind != "gitlab":
        raise ActionError(f"Der Dienst '{svc.name}' ist kein GitLab-Zugang.")
    return gitlab.GitLab(svc.cfg["base_url"], svc.password, svc.cfg.get("timezone") or config.DEFAULT_TZ)


def blog_client(svc) -> blog.Blog:
    if svc.kind != "wordpress":
        raise ActionError(f"Der Dienst '{svc.name}' ist kein WordPress-Blog.")
    return blog.Blog(svc.cfg["base_url"], svc.cfg["username"], svc.password)


def _blog_live(svc, p):
    """Freigegebene Live-Änderungen am Blog ausführen; der Stand fürs Rückgängig wird erst jetzt gelesen."""
    b = blog_client(svc)
    undo = []
    for op in p["ops"]:
        if op.get("snapshot"):
            cur = b.call("GET", op["path"], params={"context": "edit"})[0]
            raw = lambda k: (cur.get(k) or {}).get("raw", "") if isinstance(cur.get(k), dict) and "raw" in (cur.get(k) or {}) else cur.get(k)
            undo.append({"method": "POST", "path": op["path"], "data": {k: raw(k) for k in op["snapshot"]}})
        res = b.call(op["method"], op["path"], op.get("data"), params=op.get("params"))[0]
        if op.get("undo"):
            undo.append(op["undo"])
        if op.get("undo_create") and isinstance(res, dict) and res.get("id"):
            path, _, q = op["undo_create"].format(id=res["id"]).partition("?")
            undo.append({"method": "DELETE", "path": path, "params": dict(x.split("=") for x in q.split("&")) if q else None})
    return ({"status": "ausgeführt", "was": p.get("title")},
            {"kind": "blog_restore", "service": svc.name, "text": "Vorigen Stand wiederhergestellt.", "steps": undo[::-1]} if undo else None)


def _blog_publish(svc, p):
    b = blog_client(svc)
    data = {"status": "future", "date": p["date"]} if p.get("date") else {"status": "publish"}
    post = b.call("POST", f"/{p.get('kind', 'posts')}/{int(p['id'])}", data)[0]
    return {"status": "geplant" if post.get("status") == "future" else "veröffentlicht", "titel": p.get("title"),
            "link": post.get("link"), "datum": post.get("date"),
            "hinweis": "Veröffentlichen lässt sich nicht zurückholen: Feeds, Newsletter und Benachrichtigungen sind dann schon raus."}, None


def _blog_trash(svc, p):
    blog_client(svc).call("DELETE", f"/{p.get('kind', 'posts')}/{int(p['id'])}")
    return {"status": "im Papierkorb", "titel": p.get("title"),
            "hinweis": "Im Papierkorb von WordPress, dort 30 Tage wiederherstellbar."}, None


def wiki_client(svc) -> wiki.Wiki:
    if svc.kind != "bookstack":
        raise ActionError(f"Der Dienst '{svc.name}' ist kein BookStack-Wiki.")
    return wiki.Wiki(svc.cfg["base_url"], svc.cfg["username"], svc.password)


def _wiki_delete(svc, p):
    wiki_client(svc).delete_page(p["page"])
    return {"status": "gelöscht", "hinweis": "Die Seite liegt jetzt im Papierkorb des Wikis und lässt sich dort "
            "von einem Administrator wiederherstellen."}, None


def tickets_client(svc) -> osticket.Tickets:
    if svc.kind != "osticket":
        raise ActionError(f"Der Dienst '{svc.name}' ist kein osTicket.")
    return osticket.Tickets(svc.cfg["base_url"], svc.password)


def _osticket_reply(svc, p):
    t = tickets_client(svc)
    r = t.reply(p["number"], p["text"], p.get("status_id") or 0, p.get("signature") or "mine", cloud_files(p.get("cloud")))
    tk = r.get("ticket") or {}
    return {"status": "gesendet", "ticket": p["number"], "ticket_status": tk.get("status"),
            "hinweis": "Die Antwort steht im Ticket und osTicket hat den Nutzer per Mail benachrichtigt. "
                       "Das lässt sich nicht zurückholen."}, None


def _nc_app(svc, key: str, cls, name: str):
    if svc.kind != "dav" or not svc.cfg.get("base_url"):
        raise ActionError(f"Der Dienst '{svc.name}' ist keine Nextcloud. {name} gibt es nur bei Nextcloud-Diensten.")
    if not svc.cfg.get(key):
        raise ActionError(f"{name} ist beim Dienst '{svc.name}' nicht eingeschaltet. "
                          "Der Nutzer kann es in der Weboberfläche einschalten.")
    return cls(svc.cfg["base_url"], svc.cfg["username"], svc.password)


def planner_client(svc) -> ncapps.Planner:
    return _nc_app(svc, "planner", ncapps.Planner, "School Planner")


def ledger_client(svc) -> ncapps.Ledger:
    return _nc_app(svc, "ledger", ncapps.Ledger, "NextLedger")


def cookbook_client(svc) -> ncapps.Cookbook:
    return _nc_app(svc, "cookbook", ncapps.Cookbook, "Das Kochbuch")


def family_client(svc) -> ncapps.Family:
    return _nc_app(svc, "familytable", ncapps.Family, "Familytable")


def _cookbook_delete(svc, p):
    cookbook_client(svc).call("DELETE", f"/v1/recipes/{int(p['id'])}")
    return {"status": "gelöscht", "rezept": p.get("name"),
            "hinweis": "Der Rezeptordner liegt im Papierkorb der Nextcloud, sofern der Papierkorb dort aktiv ist."}, None


def _family_delete_proposal(svc, p):
    fm = family_client(svc)
    fm.call("DELETE", f"/v1/families/{int(p['family'])}/proposals/{int(p['id'])}")
    return {"status": "gelöscht", "vorschlag": p.get("title"), "hinweis": "Stimmen für diesen Vorschlag sind weg."}, None


def _planner_delete(svc, p):
    pl = planner_client(svc)
    course = None if p.get("item") else pl.lesson(p["lesson"])[0].get("id")
    pl.write("DELETE", f"/items/{int(p['item'])}" if p.get("item") else f"/lessons/{int(p['lesson'])}")
    return {"status": "gelöscht", "hinweis": "School Planner hat keinen Papierkorb; das lässt sich nicht zurückholen.",
            "kursseite": pl.republish(course) if course else "von der App aktualisiert"}, None


def _ledger_document(svc, p):
    """Legt eine Rechnung oder ein Angebot samt Positionen an (verbraucht eine Belegnummer)."""
    lg = ledger_client(svc)
    kind = p["doc"]                       # "invoices" oder "offers"
    doc = lg.call("POST", f"/{kind}", p["head"])
    failed = []
    for row in p["rows"]:
        try:
            lg.call("POST", f"/{kind}/{int(doc['id'])}/items", row)
        except ncapps.AppError as e:
            failed.append(f"{row['name']}: {e}")
    return {"status": "angelegt", "id": doc.get("id"), "nummer": doc.get("number"),
            "positionen_fehlgeschlagen": failed}, None


def _files_delete(svc, p):
    files_client(svc).delete(p["path"])
    return {"status": "gelöscht", "hinweis": "Die Datei liegt jetzt im Papierkorb der Nextcloud und lässt sich dort "
            "wiederherstellen."}, None


def _newsletter_schedule(svc, p):
    n = blog_client(svc).news("POST", f"/{int(p['id'])}/schedule", {"at": p["at"], "version": p["version"]})
    return {"status": "eingeplant", "id": n["id"], "betreff": n["subject"], "termin": (n["scheduled_at"] or "").replace("T", " ")[:16],
            "hinweis": "Bis zum Termin hebt newsletter_unschedule die Einplanung wieder auf."}, None


def _newsletter_unschedule(svc, p):
    n = blog_client(svc).news("POST", f"/{int(p['id'])}/unschedule")
    return {"status": "Einplanung aufgehoben, wieder Entwurf", "id": n["id"], "betreff": n["subject"],
            "hinweis": "Zum erneuten Einplanen newsletter_schedule verwenden."}, None


RUN = {"newsletter_schedule": _newsletter_schedule, "newsletter_unschedule": _newsletter_unschedule, "blog_live": _blog_live, "blog_publish": _blog_publish, "blog_trash": _blog_trash, "cookbook_delete": _cookbook_delete, "family_delete_proposal": _family_delete_proposal,
       "osticket_reply": _osticket_reply, "planner_delete": _planner_delete, "ledger_document": _ledger_document, "files_delete": _files_delete, "wiki_delete": _wiki_delete, "deck_delete": _deck_delete, "mail_send": _send, "mail_delete": _move, "mail_move": _move, "dav_delete": _dav_delete,
       "contacts_copy": _contacts_copy}


def undo(log_id: int) -> str:
    row = db.one("SELECT * FROM audit WHERE id=? AND user_id=?", (log_id, db.uid()))
    if not row or not row["undo"]:
        raise ActionError("Für diesen Eintrag gibt es nichts rückgängig zu machen.")
    if row["undone"]:
        raise ActionError("Wurde bereits rückgängig gemacht.")
    u = json.loads(crypto.dec(row["undo"]))
    svc = db.service(u["service"])
    if not svc or not (svc.perms["organize"] or (u["kind"] == "blog_restore" and (svc.perms["draft"] or svc.perms["send"]))):
        raise ActionError("Dienst fehlt oder darf nicht organisiert werden.")
    if u["kind"].startswith(("planner_", "ledger_", "cookbook_", "family_")):
        app = {"planner": planner_client, "ledger": ledger_client, "cookbook": cookbook_client,
               "family": family_client}[u["kind"].split("_")[0]](svc)
        for step in u["steps"]:                       # [{method, path, data}] oder {publish: Kurs}
            if "publish" in step:                     # Kursseite auffrischen: nur wenn es schon eine gibt, Fehler unkritisch
                app.forget()
                app.republish(step["publish"])
                continue
            app.call(step["method"], step["path"], step.get("data"))
        if u["kind"].startswith("planner_"):
            app.forget()
        text = u.get("text") or "Zurückgenommen."
        db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
        db.audit("undo", svc.name, f"Rückgängig #{log_id}: {text}")
        return text
    if u["kind"] == "gitlab_restore":
        g = gitlab_client(svc)
        for step in u["steps"]:
            g.call(step["method"], step["path"], step.get("data"))
        gitlab.forget((db.uid(), svc.name), u.get("project"))
        db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
        db.audit("undo", svc.name, f"Rückgängig #{log_id}: {u['text']}")
        return u["text"]
    if u["kind"] == "blog_restore":
        b = blog_client(svc)
        for step in u["steps"]:
            b.call(step["method"], step["path"], step.get("data"), params=step.get("params"), root=step.get("root") or "/wp/v2")
        db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
        db.audit("undo", svc.name, f"Rückgängig #{log_id}: {u['text']}")
        return u["text"]
    if u["kind"].startswith("osticket_"):
        t = tickets_client(svc)
        if u["kind"] == "osticket_status":
            t.set_status(u["number"], u["status_id"])
            text = "Ticket auf den vorigen Status zurückgesetzt."
        else:
            t.assign(u["number"], u["staff_id"] or 0)
            text = "Vorige Zuweisung wiederhergestellt."
        db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
        db.audit("undo", svc.name, f"Rückgängig #{log_id}: {text}")
        return text
    if u["kind"].startswith("files_"):
        import base64
        f = files_client(svc)
        if u["kind"] == "files_move":
            f.move(u["path"], u["target"])
            text = f"Zurück nach '{u['target']}' verschoben."
        elif u["kind"] == "files_put":
            f.write(u["path"], base64.b64decode(u["data"]))
            text = "Vorigen Inhalt der Datei wiederhergestellt."
        else:
            f.delete(u["path"])
            text = "Angelegte Datei wieder entfernt (liegt im Papierkorb der Nextcloud)."
        db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
        db.audit("undo", svc.name, f"Rückgängig #{log_id}: {text}")
        return text
    if u["kind"].startswith("wiki_"):
        w = wiki_client(svc)
        if u["kind"] == "wiki_put":
            w.update_page(u["page"], u["fields"])
            text = "Seite auf den vorigen Stand zurückgesetzt."
        else:
            w.delete_page(u["page"])
            text = "Angelegte Seite wieder entfernt (liegt im Papierkorb des Wikis)."
        db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
        db.audit("undo", svc.name, f"Rückgängig #{log_id}: {text}")
        return text
    if u["kind"].startswith("deck_"):
        d = deck_client(svc)
        if u["kind"] == "deck_put":
            d.put_card(u["board"], u["stack"], u["card"], u["fields"])
            text = "Karte auf den vorigen Stand zurückgesetzt."
        elif u["kind"] == "deck_move" and u.get("target_board"):
            if not d.transfer_card(u["board"], u["stack"], u["card"], u["target_board"], u["target"], u.get("order", 0)):
                raise ActionError("Deck hat die Karte nicht zurück ins vorige Board verschoben.")
            text = "Karte zurück ins vorige Board verschoben."
        elif u["kind"] == "deck_move":
            d.move_card(u["board"], u["stack"], u["card"], u["target"], u.get("order", 0))
            text = "Karte zurück in den vorigen Stapel verschoben."
        elif u["kind"] == "deck_transfer_copy":
            d.put_card(u["old_board"], u["old_stack"], u["old_card"], {"archived": False})
            d.delete_card(u["board"], u["stack"], u["card"])
            text = "Kopie entfernt, Original-Karte wieder aus dem Archiv geholt."
        else:
            d.delete_card(u["board"], u["stack"], u["card"])
            text = "Angelegte Karte wieder entfernt."
        db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
        db.audit("undo", svc.name, f"Rückgängig #{log_id}: {text}")
        return text
    if u["kind"] == "mail_move":
        with mail.Imap(svc.cfg, svc.password) as m:
            m.move(u["folder"], u["uids"], u["target"])
        text = f"{len(u['uids'])} Nachricht(en) zurück nach '{u['target']}' verschoben."
    else:
        d = dav.Dav(svc.cfg["username"], svc.password)
        base = svc.cfg["caldav_url"] if u["dkind"] == "cal" else svc.cfg["carddav_url"]
        if u["kind"] == "dav_put":
            for it in u["items"]:
                d.owned(base, u["dkind"], it["url"])
                d.put(it["url"], it["body"], it["ctype"])
            text = f"{len(u['items'])} Eintrag/Einträge wiederhergestellt."
        else:
            for url in u["urls"]:
                d.owned(base, u["dkind"], url)
                d.delete(url)
            text = f"{len(u['urls'])} Eintrag/Einträge wieder entfernt."
    db.x("UPDATE audit SET undone=1 WHERE id=?", (log_id,))
    db.audit("undo", svc.name, f"Rückgängig #{log_id}: {text}")
    return text
