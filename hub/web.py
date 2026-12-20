"""Weboberfläche: Login mit TOTP, Dienste, Freigaben, Protokoll, Notschalter."""
import datetime as dt
import hmac
import json
import os
import re
import time
from urllib.parse import quote

import anyio
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from . import actions, blog, config, crypto, dav, db, deck, files, gitlab, kuma, mail, ncapps, oauth, osticket, wiki
from .tools import mcp

HERE = os.path.dirname(__file__)
env = Environment(loader=FileSystemLoader(os.path.join(HERE, "templates")), autoescape=select_autoescape(["html"]))
env.filters["ts"] = lambda t: dt.datetime.fromtimestamp(t).strftime("%d.%m.%Y %H:%M") if t else ""

PRESETS = {
    "nextcloud": "Nextcloud",
    "icloud": "Apple iCloud",
    "custom": "Anderer CalDAV-/CardDAV-Server",
}


def render(request: Request, template: str, status: int = 200, **ctx) -> HTMLResponse:
    if "csrf" not in request.session:
        request.session["csrf"] = crypto.new_token(18)
    me = current(request)
    ctx.update(version=config.VERSION, csrf=request.session["csrf"], user=me["username"] if me else None,
               is_admin=bool(me and me["is_admin"]), flash=request.session.pop("flash", None))
    return HTMLResponse(env.get_template(template).render(**ctx), status_code=status)


def go(request: Request, url: str, flash: str = None) -> RedirectResponse:
    if flash:
        request.session["flash"] = flash
    return RedirectResponse(url, status_code=303)


def current(request: Request):
    """Das angemeldete Konto oder None. Gesperrte, gelöschte und zurückgesetzte Konten fliegen sofort raus."""
    uid = request.session.get("auth")
    if not isinstance(uid, int) or time.time() - request.session.get("auth_ts", 0) >= config.SESSION_TTL:
        return None
    u = db.user(uid)
    if not u or not u["active"] or u["session_epoch"] != request.session.get("epoch"):
        return None
    return u


def logged_in(request: Request) -> bool:
    return current(request) is not None


async def form_ok(request: Request):
    """Liest ein Formular und prüft das CSRF-Token."""
    form = await request.form()
    token = request.session.get("csrf", "")
    if not token or not hmac.compare_digest(str(form.get("csrf", "")), token):
        return None
    return form


def page(path: str, methods=("GET",), public: bool = False, admin: bool = False):
    def deco(fn):
        async def handler(request: Request) -> Response:
            me = None if public else current(request)
            if not public and me is None:
                return RedirectResponse("/login?next=" + quote(str(request.url.path) + (
                    "?" + request.url.query if request.url.query else "")), status_code=303)
            if admin and not me["is_admin"]:
                return HTMLResponse("Nur für Admins.", status_code=403)
            # Ohne eingerichteten zweiten Faktor gibt es nur die Einrichtung und das Abmelden.
            if me is not None and not me["totp_secret"] and path not in ("/totp", "/logout"):
                return RedirectResponse("/totp", status_code=303)
            form = None
            if request.method == "POST":
                form = await form_ok(request)
                if form is None:
                    return HTMLResponse("Formular abgelaufen. Bitte Seite neu laden.", status_code=400)
            # Alles in dieser Anfrage sieht nur die Daten des angemeldeten Kontos.
            ctx = db.set_user(me["id"] if me else None)
            try:
                return await fn(request, form)
            finally:
                db.reset_user(ctx)
        mcp.custom_route(path, methods=list(methods))(handler)
        return fn
    return deco


def safe_next(url: str) -> str:
    return url if url and url.startswith("/") and not url.startswith("//") else "/"


# ---------------- Login ----------------

USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,31}")
_DUMMY_HASH = None


def clean_username(value: str) -> str:
    name = str(value or "").strip().lower()
    if not USERNAME_RE.fullmatch(name):
        raise ValueError("Benutzername: 3 bis 32 Zeichen aus a–z, 0–9, Punkt, Bindestrich, Unterstrich.")
    return name


def throttled(ip: str, username: str) -> bool:
    since = time.time() - 900
    db.x("DELETE FROM login_attempts WHERE ts < ?", (time.time() - 86400,))
    mine = db.one("SELECT COUNT(*) c FROM login_attempts WHERE ts>? AND ok=0 AND ip=?", (since, ip))["c"]
    name = db.one("SELECT COUNT(*) c FROM login_attempts WHERE ts>? AND ok=0 AND username=?", (since, username))["c"]
    total = db.one("SELECT COUNT(*) c FROM login_attempts WHERE ts>? AND ok=0", (since,))["c"]
    return mine >= 5 or name >= 8 or total >= 60


def start_session(request: Request, u) -> None:
    request.session.clear()
    request.session.update(auth=u["id"], auth_ts=time.time(), epoch=u["session_epoch"], csrf=crypto.new_token(18))


@page("/login", ("GET", "POST"), public=True)
async def login(request, form):
    global _DUMMY_HASH
    nxt = safe_next(request.query_params.get("next", "/"))
    if form is None:
        return render(request, "login.html", next=nxt)
    ip = request.client.host if request.client else "?"
    username = str(form.get("username", "")).strip().lower()[:64]
    if throttled(ip, username):
        return render(request, "login.html", 429, next=nxt, error="Zu viele Fehlversuche. Bitte 15 Minuten warten.")
    u = db.user_by_name(username) if username else None
    if _DUMMY_HASH is None:
        _DUMMY_HASH = await anyio.to_thread.run_sync(crypto.hash_pw, crypto.new_token(12))
    # Auch bei unbekanntem Namen wird ein Hash geprüft: die Antwortzeit verrät nicht, welche Konten es gibt.
    stored = u["pw_hash"] if u and u["pw_hash"] else _DUMMY_HASH
    ok = await anyio.to_thread.run_sync(crypto.check_pw, str(form.get("password", "")), stored)
    ok = bool(ok and u and u["pw_hash"] and u["active"])
    if ok and u["totp_secret"]:
        counter = crypto.totp_verify(crypto.dec(u["totp_secret"]), str(form.get("code", "")), int(u["totp_last"] or 0))
        ok = counter is not None
        if ok:
            db.set_user_field(u["id"], totp_last=counter)
    db.x("INSERT INTO login_attempts(ts,ip,ok,username) VALUES(?,?,?,?)", (time.time(), ip, 1 if ok else 0, username))
    if not ok:
        return render(request, "login.html", 401, next=nxt, error="Anmeldung fehlgeschlagen.")
    db.set_user_field(u["id"], last_login=time.time())
    start_session(request, u)
    return go(request, nxt if u["totp_secret"] else "/totp")


@page("/totp", ("GET", "POST"))
async def totp(request, form):
    me = db.user()
    if me["totp_secret"]:
        return go(request, "/")
    if form is None or "totp_new" not in request.session:
        request.session["totp_new"] = crypto.totp_new()
    secret = request.session["totp_new"]
    error = None
    if form is not None:
        counter = crypto.totp_verify(secret, str(form.get("code", "")))
        if counter is not None:
            db.set_user_field(me["id"], totp_secret=crypto.enc(secret), totp_last=counter)
            request.session.pop("totp_new", None)
            db.audit("konto", "", "Zwei-Faktor-Anmeldung eingerichtet")
            return go(request, "/", "Zwei-Faktor-Anmeldung ist eingerichtet.")
        error = "Der Code stimmt nicht. Bitte erneut versuchen."
    uri = crypto.totp_uri(secret, me["username"], config.BASE_URL.split("//")[-1])
    svg = None
    try:
        import io
        import segno
        buf = io.BytesIO()
        segno.make(uri, error="m").save(buf, kind="svg", scale=5, xmldecl=False, nl=False)
        svg = "data:image/svg+xml;base64," + __import__("base64").b64encode(buf.getvalue()).decode()
    except Exception:
        pass
    return render(request, "totp.html", secret=secret, uri=uri, qr=svg, error=error)


def needs_totp() -> bool:
    return not db.user()["totp_secret"]


@page("/logout", ("POST",))
async def logout(request, form):
    request.session.clear()
    return go(request, "/login")


# ---------------- Übersicht ----------------

@page("/")
async def home(request, form):
    if needs_totp():
        return go(request, "/totp")
    actions.expire()
    pending = db.q("SELECT * FROM pending WHERE status='offen' AND user_id=? ORDER BY ts DESC", (db.uid(),))
    return render(request, "home.html", services=db.services(), pending=pending, grants=oauth.grants(db.uid()),
                  enabled=db.hub_enabled(), confirm_web=db.confirm_in_web(), base=config.BASE_URL)


@page("/settings", ("POST",))
async def settings(request, form):
    what = form.get("action")
    if what == "lock":
        db.set_user_field(db.uid(), claude_enabled=0)
        oauth.revoke_all(db.uid())
        db.audit("notschalter", "", "Zugriff gesperrt, alle Verbindungen getrennt")
        return go(request, "/", "Zugriff gesperrt. Alle Verbindungen zu Claude sind getrennt.")
    if what == "unlock":
        db.set_user_field(db.uid(), claude_enabled=1)
        db.audit("notschalter", "", "Zugriff wieder erlaubt")
        return go(request, "/", "Zugriff wieder erlaubt. Claude muss neu verbunden werden.")
    if what == "confirm_web":
        db.set_user_field(db.uid(), confirm_web=1 if form.get("value") == "1" else 0)
        return go(request, "/", "Freigabe-Einstellung gespeichert.")
    if what == "revoke":
        oauth.revoke_grant(str(form.get("grant_id", "")), db.uid())
        return go(request, "/", "Verbindung getrennt.")
    return go(request, "/")


# ---------------- Dienste ----------------

def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:30] or "dienst"


def read_service_form(form, kind: str, old: dict = None) -> tuple:
    g = lambda k, d="": str(form.get(k, d)).strip()
    cfg = dict(old or {})
    cfg["username"] = g("username")
    if kind == "bookstack":
        base = g("base_url").rstrip("/")
        if base.endswith("/api"):
            base = base[:-4]
        if not base.startswith("https://"):
            raise ValueError("Die Wiki-Adresse muss mit https:// beginnen.")
        cfg["base_url"] = base
    elif kind == "osticket":
        base = re.sub(r"/(scp|api)(/.*)?$", "", g("base_url").rstrip("/"))
        if not base.startswith("https://"):
            raise ValueError("Die osTicket-Adresse muss mit https:// beginnen.")
        cfg.update(base_url=base, username="api-key")
    elif kind == "wordpress":
        base = re.sub(r"/(wp-json|wp-admin|wp-login\.php)(/.*)?$", "", g("base_url").rstrip("/"))
        if not base.startswith("https://"):
            raise ValueError("Die Blog-Adresse muss mit https:// beginnen.")
        cfg.update(base_url=base, site_admin=form.get("site_admin") == "1")
    elif kind == "gitlab":
        base = re.sub(r"/(api/v4|-/.*|users/.*)$", "", g("base_url").rstrip("/"))
        if not base.startswith("https://"):
            raise ValueError("Die GitLab-Adresse muss mit https:// beginnen.")
        cfg.update(base_url=base, username="token", timezone=g("timezone") or cfg.get("timezone") or config.DEFAULT_TZ)
    elif kind == "kuma":
        base = re.sub(r"/(api|dashboard)(/.*)?$", "", g("base_url").rstrip("/"))
        if not base.startswith("https://"):
            raise ValueError("Die Kuma-Adresse muss mit https:// beginnen.")
        cfg.update(base_url=base, username="push")
    elif kind == "mail":
        cfg.update(
            imap_host=g("imap_host"), imap_port=int(g("imap_port", "993") or 993), imap_security=g("imap_security", "ssl"),
            smtp_host=g("smtp_host"), smtp_port=int(g("smtp_port", "587") or 587),
            smtp_security=g("smtp_security", "starttls"), from_address=g("from_address") or g("username"),
            from_name=g("from_name"), save_sent=form.get("save_sent") == "1",
            drafts_folder=g("drafts_folder"), sent_folder=g("sent_folder"), trash_folder=g("trash_folder"))
        if not cfg["imap_host"]:
            raise ValueError("IMAP-Server fehlt.")
    else:
        preset = g("preset", "custom")
        if preset not in PRESETS:
            preset = "custom"
        cfg["preset"] = preset
        if preset == "nextcloud":
            base = g("base_url").rstrip("/")
            if not base.startswith("https://"):
                raise ValueError("Die Nextcloud-Adresse muss mit https:// beginnen.")
            root = re.sub(r"/remote\.php/dav.*$", "", base) + "/remote.php/dav/"
            cfg.update(base_url=base, caldav_url=root if form.get("use_cal") == "1" else "",
                       carddav_url=root if form.get("use_card") == "1" else "", deck=form.get("use_deck") == "1",
                       files=form.get("use_files") == "1", planner=form.get("use_planner") == "1",
                       ledger=form.get("use_ledger") == "1", cookbook=form.get("use_cookbook") == "1",
                       familytable=form.get("use_familytable") == "1",
                       files_root="/".join(files.clean(g("files_root"))))
        elif preset == "icloud":
            cfg.update(caldav_url="https://caldav.icloud.com/" if form.get("use_cal") == "1" else "",
                       carddav_url="https://contacts.icloud.com/" if form.get("use_card") == "1" else "")
        else:
            cfg.update(caldav_url=g("caldav_url"), carddav_url=g("carddav_url"))
            for u in (cfg["caldav_url"], cfg["carddav_url"]):
                if u and not u.startswith("https://"):
                    raise ValueError("Server-Adressen müssen mit https:// beginnen.")
        cfg["timezone"] = g("timezone") or config.DEFAULT_TZ
        if not any((cfg["caldav_url"], cfg["carddav_url"], cfg.get("deck"), cfg.get("files"), cfg.get("planner"), cfg.get("ledger"),
                    cfg.get("cookbook"), cfg.get("familytable"))):
            raise ValueError("Bitte mindestens eine Funktion auswählen.")
    if not cfg["username"]:
        raise ValueError("Token-ID fehlt." if kind == "bookstack" else "Benutzername fehlt.")
    perms = {p: 1 if form.get("p_" + p) == "1" else 0 for p in ("read", "organize", "draft", "send")}
    return cfg, perms


def run_test(kind: str, cfg: dict, password: str) -> str:
    dav.forget_cache()
    if kind == "kuma":
        cfg["names"] = sorted(kuma.parse_tokens(password))
        return f"{kuma.Kuma(cfg['base_url']).reachable()}, Lebenszeichen: {', '.join(cfg['names'])}"
    if kind == "mail":
        return mail.test(cfg, password)
    if kind == "gitlab":
        gl = gitlab.GitLab(cfg["base_url"], password, cfg.get("timezone") or config.DEFAULT_TZ)
        me = gl.me()
        if me.get("is_admin"):
            raise ValueError("Der Token gehört einem Admin der GitLab-Instanz. Bitte einen eigenen normalen User "
                             "(z. B. claude-hub, kein Admin) mit eigenem Token verwenden.")
        tok = gl.token_info()
        if tok and "api" not in (tok.get("scopes") or []):
            raise ValueError("Der Token braucht den Scope 'api' (read_api reicht nicht zum Anlegen und Ändern).")
        cfg["login"] = me.get("username")
        n = len(gl.projects())
        exp = tok.get("expires_at") if tok else None
        return (f"Verbindung ok: angemeldet als {me.get('username')}, {n} Projekte sichtbar"
                + (f", Token läuft ab am {exp}" if exp else ", Token ohne Ablaufdatum (besser eins setzen)" if tok else ""))
    if kind == "wordpress":
        b = blog.Blog(cfg["base_url"], cfg["username"], password)
        me = b.me()
        roles = me.get("roles") or []
        if "administrator" in roles and not cfg.get("site_admin"):
            raise ValueError("Dieser Blog-Benutzer ist Administrator. Entweder 'Website verwalten' einschalten "
                             "oder einen Benutzer mit der Rolle Autor bzw. Redakteur verwenden.")
        if cfg.get("site_admin") and "administrator" not in roles:
            raise ValueError("'Website verwalten' braucht in WordPress die Rolle Administrator für den Blog-Benutzer.")
        drafts = b.call("GET", "/posts", params={"status": "draft", "per_page": 1, "context": "edit"})[1].get("X-WP-Total", "0")
        return (f"Verbindung ok: angemeldet als {me.get('name')} (Rolle {', '.join(me.get('roles') or ['?'])}), "
                f"{drafts} eigene Entwürfe")
    if kind == "bookstack":
        return f"Verbindung ok: {len(wiki.Wiki(cfg['base_url'], cfg['username'], password).books())} Bücher"
    if kind == "osticket":
        t = osticket.Tickets(cfg["base_url"], password)
        who = t.ping()
        n = len(t.tickets(state="open", limit=100)["tickets"])
        return (f"Verbindung ok: osTicket {who.get('osticket') or '?'}, Agent {who.get('agent', {}).get('name')}, "
                f"{n}{'+' if n >= 100 else ''} offene Tickets sichtbar"
                + ("" if who.get("write") else " (Schreibzugriff ist im Plugin abgeschaltet)"))
    d, parts = dav.Dav(cfg["username"], password), []
    if cfg.get("caldav_url"):
        parts.append(f"{len(d.collections(cfg['caldav_url'], 'cal'))} Kalender")
    if cfg.get("carddav_url"):
        parts.append(f"{len(d.collections(cfg['carddav_url'], 'card'))} Adressbücher")
    if cfg.get("preset") == "nextcloud" and cfg.get("deck"):
        try:
            n = len(deck.Deck(cfg["base_url"], cfg["username"], password).boards())
            parts.append(f"{n} Deck-Boards")
        except deck.DeckError as e:
            parts.append(f"Deck nicht erreichbar ({e})")
    if cfg.get("preset") == "nextcloud" and cfg.get("files"):
        try:
            n = len(files.Files(cfg["base_url"], cfg["username"], password, cfg.get("files_root") or "").listing("/"))
            where = "/" + cfg["files_root"] if cfg.get("files_root") else "oberste Ebene"
            parts.append(f"Dateien erreichbar ({n} Einträge, {where})")
        except files.FilesError as e:
            parts.append(f"Dateien nicht erreichbar ({e})")
    if cfg.get("preset") == "nextcloud" and cfg.get("planner"):
        try:
            pl = ncapps.Planner(cfg["base_url"], cfg["username"], password)
            n = len(pl.data(fresh=True).get("courses") or [])
            parts.append(f"School Planner: {n} Kurse" + (" (nur Lesezugriff möglich)" if pl.data().get("eingeschraenkt") else ""))
        except ncapps.AppError as e:
            parts.append(f"School Planner nicht erreichbar ({e})")
    if cfg.get("preset") == "nextcloud" and cfg.get("ledger"):
        try:
            n = len(ncapps.Ledger(cfg["base_url"], cfg["username"], password).call("GET", "/customers") or [])
            parts.append(f"NextLedger: {n} Kunden")
        except ncapps.AppError as e:
            parts.append(f"NextLedger nicht erreichbar ({e})")
    if cfg.get("preset") == "nextcloud" and cfg.get("cookbook"):
        try:
            n = len(ncapps.Cookbook(cfg["base_url"], cfg["username"], password).stubs())
            parts.append(f"Kochbuch: {n} Rezepte")
        except ncapps.AppError as e:
            parts.append(f"Kochbuch nicht erreichbar ({e})")
    if cfg.get("preset") == "nextcloud" and cfg.get("familytable"):
        try:
            fams = ncapps.Family(cfg["base_url"], cfg["username"], password).families()
            parts.append("Familytable: " + (", ".join(f["name"] + (" (Elternteil)" if f.get("isParent") else "") for f in fams)
                                            or "noch keine Familie"))
        except ncapps.AppError as e:
            parts.append(f"Familytable nicht erreichbar ({e})")
    return "Verbindung ok: " + ", ".join(parts)


@page("/services/new", ("GET", "POST"))
async def service_new(request, form):
    kind = request.query_params.get("kind", "mail")
    if kind not in ("mail", "dav", "bookstack", "osticket", "kuma", "wordpress", "gitlab"):
        kind = "mail"
    if form is None:
        preset = request.query_params.get("preset", "custom")
        return render(request, "service.html", kind=kind, svc=None, cfg={}, perms={"read": True}, presets=PRESETS,
                      preset_q=preset if preset in PRESETS else "custom")
    try:
        cfg, perms = read_service_form(form, kind)
        password = str(form.get("password", ""))
        if not password:
            raise ValueError("Token-Secret fehlt." if kind == "bookstack" else "API-Key fehlt." if kind == "osticket"
                             else "Push-Tokens fehlen." if kind == "kuma" else "Anwendungspasswort fehlt." if kind == "wordpress" else "Token fehlt." if kind == "gitlab"
                             else "Passwort fehlt.")
        label = str(form.get("label", "")).strip() or cfg["username"]
        name = slug(str(form.get("name", "")) or label)
        if db.service(name):
            raise ValueError(f"Der Kurzname '{name}' ist schon vergeben.")
        result = await anyio.to_thread.run_sync(run_test, kind, cfg, password)
    except Exception as e:
        return render(request, "service.html", 400, kind=kind, svc=None, cfg=dict(form), presets=PRESETS,
                      perms={p: form.get("p_" + p) == "1" for p in ("read", "organize", "draft", "send")},
                      error=str(e), label=form.get("label", ""), name=form.get("name", ""))
    db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
         (db.uid(), name, label, kind, json.dumps(cfg), crypto.enc(password), perms["read"], perms["organize"],
          perms["draft"], perms["send"], time.time()))
    db.audit("dienst", name, "Dienst angelegt")
    return go(request, "/", f"'{label}' angebunden. {result}")


@page("/services/{sid:int}", ("GET", "POST"))
async def service_edit(request, form):
    svc = db.service(request.path_params["sid"])
    if not svc:
        return go(request, "/", "Dienst nicht gefunden.")
    if form is None:
        return render(request, "service.html", kind=svc.kind, svc=svc, cfg=svc.cfg, perms=svc.perms,
                      presets=PRESETS, label=svc.label, name=svc.name)
    if form.get("action") == "delete":
        db.x("DELETE FROM services WHERE id=? AND user_id=?", (svc.id, db.uid()))
        db.audit("dienst", svc.name, "Dienst entfernt")
        return go(request, "/", f"'{svc.label}' entfernt.")
    try:
        cfg, perms = read_service_form(form, svc.kind, svc.cfg)
        password = str(form.get("password", "")) or svc.password
        result = await anyio.to_thread.run_sync(run_test, svc.kind, cfg, password)
    except Exception as e:
        return render(request, "service.html", 400, kind=svc.kind, svc=svc, cfg=dict(svc.cfg, **dict(form)),
                      perms={p: form.get("p_" + p) == "1" for p in ("read", "organize", "draft", "send")},
                      presets=PRESETS, error=str(e), label=form.get("label", svc.label), name=svc.name)
    db.x("UPDATE services SET label=?, config=?, secret=?, p_read=?, p_organize=?, p_draft=?, p_send=? WHERE id=? AND user_id=?",
         (str(form.get("label", "")).strip() or svc.label, json.dumps(cfg), crypto.enc(password), perms["read"],
          perms["organize"], perms["draft"], perms["send"], svc.id, db.uid()))
    db.audit("dienst", svc.name, "Dienst geändert")
    return go(request, "/", f"Gespeichert. {result}")


# ---------------- Freigaben, Protokoll, Rückgängig ----------------

@page("/pending/{aid}", ("POST",))
async def pending_decide(request, form):
    aid = request.path_params["aid"]
    try:
        if form.get("action") == "approve":
            res = await anyio.to_thread.run_sync(actions.execute, aid, "web")
            return go(request, "/", "Ausgeführt: " + str(res.get("status", "")))
        actions.cancel(aid)
        return go(request, "/", "Abgelehnt.")
    except Exception as e:
        return go(request, "/", f"Fehler: {e}")


@page("/log")
async def log(request, form):
    rows = db.q("SELECT id, ts, tool, service, summary, ok, undo IS NOT NULL AS can_undo, undone FROM audit "
                "WHERE user_id=? ORDER BY id DESC LIMIT 300", (db.uid(),))
    return render(request, "log.html", rows=rows)


@page("/undo/{lid:int}", ("POST",))
async def undo(request, form):
    try:
        text = await anyio.to_thread.run_sync(actions.undo, request.path_params["lid"])
    except Exception as e:
        text = f"Fehler: {e}"
    return go(request, "/log", text)


# ---------------- Zustimmung für Claude ----------------

@page("/consent", ("GET", "POST"))
async def consent(request, form):
    rid = request.query_params.get("req", "")
    info = oauth.pending_request(rid)
    if not info:
        return render(request, "message.html", 400, title="Anfrage abgelaufen",
                      text="Bitte die Verbindung in Claude neu starten.")
    if not db.hub_enabled():
        return render(request, "message.html", 403, title="Zugriff gesperrt",
                      text="Der Zugriff ist über den Notschalter gesperrt. Bitte zuerst in der Übersicht wieder erlauben.")
    if needs_totp():
        return go(request, "/totp")
    if form is None:
        return render(request, "consent.html", info=info, rid=rid, account=db.user()["username"])
    try:
        url = oauth.approve(rid, db.uid()) if form.get("action") == "approve" else oauth.deny(rid)
    except ValueError as e:
        return render(request, "message.html", 400, title="Fehler", text=str(e))
    if form.get("action") == "approve":
        db.audit("verbindung", "", f"Claude-Verbindung erlaubt ({info['client_name']})")
    return RedirectResponse(url, status_code=303)


# ---------------- Eigenes Konto ----------------

@page("/account", ("GET", "POST"))
async def account(request, form):
    me = db.user()
    if form is None:
        return render(request, "account.html", me=me)
    try:
        if form.get("action") == "rename":
            name = clean_username(form.get("username"))
            other = db.user_by_name(name)
            if other and other["id"] != me["id"]:
                raise ValueError("Dieser Benutzername ist vergeben.")
            db.set_user_field(me["id"], username=name)
            db.audit("konto", "", f"Benutzername geändert auf {name}")
            return go(request, "/account", "Benutzername geändert.")
        if form.get("action") == "password":
            if not await anyio.to_thread.run_sync(crypto.check_pw, str(form.get("current", "")), me["pw_hash"]):
                raise ValueError("Das aktuelle Passwort stimmt nicht.")
            new = check_new_password(form)
            pw = await anyio.to_thread.run_sync(crypto.hash_pw, new)
            # Neue Sitzungsnummer: alle anderen Browser-Anmeldungen dieses Kontos enden.
            db.set_user_field(me["id"], pw_hash=pw, session_epoch=me["session_epoch"] + 1)
            db.audit("konto", "", "Passwort geändert")
            start_session(request, db.user())
            return go(request, "/account", "Passwort geändert. Andere Anmeldungen wurden beendet.")
    except ValueError as e:
        return render(request, "account.html", 400, me=me, error=str(e))
    return go(request, "/account")


def check_new_password(form) -> str:
    new = str(form.get("password", ""))
    if len(new) < 12:
        raise ValueError("Das Passwort braucht mindestens 12 Zeichen.")
    if new != str(form.get("password2", "")):
        raise ValueError("Die beiden Passwörter stimmen nicht überein.")
    return new


# ---------------- Konten verwalten (nur Admins) ----------------
# Admins legen Konten an, sperren und löschen sie. Sie sehen weder Dienste noch Protokoll anderer Konten.

def new_invite(kind: str, username: str, user_id=None, is_admin: bool = False) -> str:
    token = crypto.new_token(24)
    db.x("DELETE FROM invites WHERE expires < ?", (time.time(),))
    if user_id is not None:
        db.x("DELETE FROM invites WHERE user_id=?", (int(user_id),))
    else:
        db.x("DELETE FROM invites WHERE kind='neu' AND username=?", (username,))
    db.x("INSERT INTO invites(hash,kind,username,user_id,is_admin,expires,created_by,ts) VALUES(?,?,?,?,?,?,?,?)",
         (crypto.tok_hash(token), kind, username, user_id, 1 if is_admin else 0, time.time() + config.INVITE_TTL,
          db.uid(), time.time()))
    return f"{config.BASE_URL}/invite/{token}"


def admin_count(exclude=None) -> int:
    return sum(1 for u in db.users() if u["is_admin"] and u["active"] and u["id"] != exclude)


@page("/users", ("GET", "POST"), admin=True)
async def users(request, form):
    me = db.user()
    link = None
    if form is not None:
        try:
            what = form.get("action")
            if what == "invite":
                name = clean_username(form.get("username"))
                if db.user_by_name(name):
                    raise ValueError("Dieser Benutzername ist vergeben.")
                link = ("Einladung für " + name, new_invite("neu", name, is_admin=form.get("is_admin") == "1"))
                db.audit("konten", "", f"Einladung für {name} erstellt")
            else:
                target = db.user(int(form.get("user_id", 0)))
                if not target:
                    raise ValueError("Konto nicht gefunden.")
                if target["id"] == me["id"] and what in ("deactivate", "delete", "demote"):
                    raise ValueError("Das eigene Konto lässt sich hier nicht sperren, löschen oder herabstufen.")
                if what in ("deactivate", "delete", "demote") and target["is_admin"] and admin_count(target["id"]) == 0:
                    raise ValueError("Es muss mindestens ein aktiver Admin bleiben.")
                if what == "deactivate":
                    db.set_user_field(target["id"], active=0, session_epoch=target["session_epoch"] + 1)
                    oauth.revoke_all(target["id"])
                    db.audit("konten", "", "Konto vom Admin gesperrt, Verbindungen getrennt", user_id=target["id"])
                    request.session["flash"] = f"{target['username']} ist gesperrt, alle Verbindungen sind getrennt."
                elif what == "activate":
                    db.set_user_field(target["id"], active=1)
                    db.audit("konten", "", "Konto vom Admin wieder freigegeben", user_id=target["id"])
                    request.session["flash"] = f"{target['username']} ist wieder freigegeben."
                elif what in ("promote", "demote"):
                    db.set_user_field(target["id"], is_admin=1 if what == "promote" else 0)
                    db.audit("konten", "", "Admin-Recht " + ("erteilt" if what == "promote" else "entzogen"), user_id=target["id"])
                elif what == "reset":
                    # Der Link setzt Passwort und zweiten Faktor neu. Der Eintrag im Protokoll des Kontos macht das sichtbar.
                    link = ("Zugang zurücksetzen für " + target["username"],
                            new_invite("reset", target["username"], user_id=target["id"]))
                    db.audit("konten", "", "Admin hat einen Link zum Zurücksetzen des Zugangs erstellt", user_id=target["id"])
                elif what == "delete":
                    if str(form.get("confirm", "")).strip().lower() != target["username"].lower():
                        raise ValueError("Zum Löschen bitte den Benutzernamen des Kontos zur Bestätigung eintippen.")
                    db.delete_user(target["id"])
                    db.audit("konten", "", f"Konto {target['username']} gelöscht")
                    request.session["flash"] = f"{target['username']} und alle zugehörigen Daten sind gelöscht."
        except ValueError as e:
            return render(request, "users.html", 400, rows=db.users(), me=me, link=None, error=str(e),
                          invites=open_invites())
    return render(request, "users.html", rows=db.users(), me=me, link=link, invites=open_invites())


def open_invites() -> list:
    return db.q("SELECT kind, username, expires FROM invites WHERE expires > ? ORDER BY ts DESC", (time.time(),))


@page("/invite/{token}", ("GET", "POST"), public=True)
async def invite(request, form):
    row = db.one("SELECT * FROM invites WHERE hash=?", (crypto.tok_hash(request.path_params["token"]),))
    if not row or row["expires"] < time.time():
        return render(request, "message.html", 400, title="Link ungültig",
                      text="Dieser Link ist abgelaufen oder wurde schon benutzt. Bitte einen neuen anfordern.")
    reset = row["kind"] == "reset"
    if form is None:
        return render(request, "invite.html", username=row["username"], reset=reset)
    try:
        new = check_new_password(form)
    except ValueError as e:
        return render(request, "invite.html", 400, username=row["username"], reset=reset, error=str(e))
    pw = await anyio.to_thread.run_sync(crypto.hash_pw, new)
    # Der Link gilt genau einmal: erst entwerten, dann anwenden.
    if db.conn().execute("DELETE FROM invites WHERE hash=?", (row["hash"],)).rowcount != 1:
        return render(request, "message.html", 400, title="Link ungültig", text="Dieser Link wurde schon benutzt.")
    if reset:
        target = db.user(row["user_id"])
        if not target:
            return render(request, "message.html", 400, title="Link ungültig", text="Das Konto gibt es nicht mehr.")
        db.set_user_field(target["id"], pw_hash=pw, totp_secret=None, totp_last=0, session_epoch=target["session_epoch"] + 1)
        db.audit("konto", "", "Zugang über Rücksetz-Link neu gesetzt (Passwort und Zwei-Faktor)", user_id=target["id"])
    else:
        if db.user_by_name(row["username"]):
            return render(request, "message.html", 400, title="Link ungültig", text="Dieses Konto gibt es schon.")
        new_id = db.x("INSERT INTO users(username,pw_hash,is_admin,created) VALUES(?,?,?,?)",
                      (row["username"], pw, row["is_admin"], time.time()))
        db.audit("konto", "", "Konto über Einladung angelegt", user_id=new_id)
    request.session.clear()
    return go(request, "/login", "Passwort gesetzt. Bitte anmelden und die Zwei-Faktor-Anmeldung einrichten.")


async def static_css(request: Request) -> Response:
    with open(os.path.join(HERE, "static", "style.css"), encoding="utf-8") as f:
        return Response(f.read(), media_type="text/css", headers={"Cache-Control": "max-age=3600"})


async def health(request: Request) -> Response:
    return Response("ok", media_type="text/plain")


mcp.custom_route("/static/style.css", methods=["GET"])(static_css)
mcp.custom_route("/healthz", methods=["GET"])(health)
