"""Konten: Trennung zwischen Konten (direkt, Weboberfläche, OAuth/MCP), Einladung, Zurücksetzen, Sperren, Löschen
und der Umstieg einer 2.x-Datenbank.   Aufruf:  python tests/test_accounts.py"""
import base64, hashlib, json, os, re, sqlite3, subprocess, sys, tempfile, time
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from cryptography.fernet import Fernet

KEY = Fernet.generate_key().decode()
ENV = dict(HUB_MASTER_KEY=KEY, HUB_SESSION_SECRET="y" * 40, HUB_BASE_URL="http://localhost:8771",
           HUB_ALLOWED_REDIRECTS="http://localhost:9999/cb")

# ---------- Umstieg von 2.x ----------
old_dir = tempfile.mkdtemp()
c = sqlite3.connect(os.path.join(old_dir, "hub.sqlite3"))
c.executescript("""
CREATE TABLE settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE services (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL,
  config TEXT NOT NULL, secret TEXT NOT NULL, p_read INTEGER DEFAULT 1, p_organize INTEGER DEFAULT 0,
  p_draft INTEGER DEFAULT 0, p_send INTEGER DEFAULT 0, created REAL);
CREATE TABLE audit (id INTEGER PRIMARY KEY, ts REAL, tool TEXT, service TEXT, summary TEXT, ok INTEGER, undo TEXT, undone INTEGER DEFAULT 0);
CREATE TABLE pending (id TEXT PRIMARY KEY, ts REAL, kind TEXT, service TEXT, params TEXT, preview TEXT, status TEXT DEFAULT 'offen', web INTEGER DEFAULT 0);
CREATE TABLE oauth_clients (client_id TEXT PRIMARY KEY, data TEXT, ts REAL);
CREATE TABLE oauth_requests (id TEXT PRIMARY KEY, client_id TEXT, params TEXT, ts REAL);
CREATE TABLE oauth_codes (code TEXT PRIMARY KEY, data TEXT, expires REAL);
CREATE TABLE oauth_tokens (hash TEXT PRIMARY KEY, kind TEXT, client_id TEXT, grant_id TEXT, scopes TEXT, resource TEXT, expires REAL, ts REAL);
CREATE TABLE login_attempts (ts REAL, ip TEXT, ok INTEGER);
""")
now = time.time()
c.executemany("INSERT INTO settings VALUES(?,?)", [("pw_hash", "ALTERHASH"), ("totp_secret", "ALTESGEHEIMNIS"), ("totp_last", "58000000"),
                                                   ("claude_enabled", "1"), ("confirm_in_web", "1"), ("anderes", "bleibt")])
c.execute("INSERT INTO services VALUES(7,'firma','Firma','mail','{\"username\":\"a\"}','SECRET',1,1,0,1,?)", (now,))
c.execute("INSERT INTO services VALUES(9,'cloud','Cloud','dav','{\"username\":\"b\"}','SECRET2',1,0,0,0,?)", (now,))
c.execute("INSERT INTO audit(ts,tool,service,summary,ok) VALUES(?,?,?,?,1)", (now, "mail_search", "firma", "3 Treffer"))
c.execute("INSERT INTO pending(id,ts,kind,service,params,preview) VALUES('p1',?,?,?,?,?)", (now, "mail_send", "firma", "x", "Vorschau"))
c.execute("INSERT INTO oauth_tokens VALUES('h1','refresh','cid','g1','hub',NULL,?,?)", (now + 9999, now))
c.execute("INSERT INTO oauth_codes VALUES('c1','{}',?)", (now + 100,))
c.commit(); c.close()
check = """
import os, json
from hub import db
db.conn()
u = db.q("SELECT * FROM users")
out = {"users": [dict(r) for r in u], "services": [dict(r) for r in db.q("SELECT id,user_id,name FROM services ORDER BY id")],
       "audit": [r["user_id"] for r in db.q("SELECT user_id FROM audit")], "pending": [r["user_id"] for r in db.q("SELECT user_id FROM pending")],
       "tokens": [r["user_id"] for r in db.q("SELECT user_id FROM oauth_tokens")], "codes": len(db.q("SELECT 1 FROM oauth_codes")),
       "settings": sorted(r["k"] for r in db.q("SELECT k FROM settings")),
       "backup": os.path.exists(os.path.join(os.environ["HUB_DATA_DIR"], "hub-vor-3.0.sqlite3"))}
with db.as_user(1):
    out["mine"] = [s.name for s in db.services()]; out["web"] = db.confirm_in_web(); out["enabled"] = db.hub_enabled()
db.x("INSERT OR IGNORE INTO services(user_id,name,label,kind,config,secret,created) VALUES(2,'firma','F','mail','{}','x',0)")   # gleicher Name, anderes Konto
print(json.dumps(out))
"""
for run in (1, 2):                      # zweiter Start: nichts wird doppelt umgestellt
    res = subprocess.run([sys.executable, "-c", check], cwd=ROOT, env=dict(os.environ, HUB_DATA_DIR=old_dir, **ENV),
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr[-800:]
    m = json.loads(res.stdout.strip().splitlines()[-1])
    assert len(m["users"]) == 1 and m["users"][0]["id"] == 1 and m["users"][0]["username"] == "admin" and m["users"][0]["is_admin"] == 1, m["users"]
    assert m["users"][0]["pw_hash"] == "ALTERHASH" and m["users"][0]["totp_secret"] == "ALTESGEHEIMNIS" and m["users"][0]["totp_last"] == 58000000
    assert m["users"][0]["confirm_web"] == 1 and m["users"][0]["claude_enabled"] == 1 and m["web"] is True and m["enabled"] is True
    assert [(s["id"], s["user_id"], s["name"]) for s in m["services"]][:2] == [(7, 1, "firma"), (9, 1, "cloud")] and sorted(m["mine"]) == ["cloud", "firma"], m
    assert m["audit"] == [1] and m["pending"] == [1] and m["tokens"] == [1] and m["codes"] == 0 and m["settings"] == ["anderes"] and m["backup"], m
print("Umstieg von 2.x: Konto 1 übernimmt Passwort, Zwei-Faktor, Dienste, Protokoll, Verbindungen; Sicherung liegt daneben: ok")

# ---------- Trennung, direkt an den Werkzeugen ----------
tmp = tempfile.mkdtemp()
os.environ.update(HUB_DATA_DIR=tmp, **ENV)
import requests
from hub import actions, crypto, db, ncapps, tools
T = tools
PW1, PW2 = "mias-langes-passwort", "annas-langes-passwort"
db.x("INSERT INTO users(id,username,pw_hash,is_admin,created) VALUES(1,'mia',?,1,?)", (crypto.hash_pw(PW1), time.time()))
db.x("INSERT INTO users(id,username,pw_hash,is_admin,created) VALUES(2,'anna',?,0,?)", (crypto.hash_pw(PW2), time.time()))
def svc(uid, name, label, kind="mail", send=1):
    return db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(?,?,?,?,?,?,1,1,1,?,?)",
                (uid, name, label, kind, json.dumps({"username": label, "imap_host": "127.0.0.1", "imap_port": 1}), crypto.enc("pw-" + label), send, time.time()))
h_firma = svc(1, "firma", "Mia Firma"); h_post = svc(1, "post", "Mia Post")
a_post = svc(2, "post", "Anna Post"); a_schule = svc(2, "schule", "Anna Schule")

def fails(fn, text=None):
    try:
        fn()
    except tools.ToolError as e:
        assert text is None or text in str(e), (text, str(e))
        return True
    raise SystemExit("Hätte scheitern müssen")

fails(lambda: T.list_services(), "Nicht angemeldet")            # ohne Konto läuft kein Werkzeug
try:
    db.services(); raise SystemExit("Dienste ohne Konto lesbar")
except db.NoUser:
    pass

with db.as_user(1):
    assert [d["service"] for d in T.list_services()["dienste"]] == ["firma", "post"]
    assert db.service("post").label == "Mia Post" and db.service(a_post) is None and db.service("schule") is None
    fails(lambda: T.mail_folders("schule"), "gibt es nicht. Vorhanden: firma, post")
    h_pending = actions.create("mail_delete", "firma", {"folder": "INBOX", "uids": [1]}, "Mias Löschung")["action_id"]
    h_log = db.audit("mail_move", "firma", "Mias Verschiebung", undo={"kind": "mail_move", "service": "firma", "moves": []})
    for _ in range(10):
        db.audit("mail_send", "firma", "[chat] Mias Mail")
    assert [p["action_id"] for p in T.pending_list()["offen"]] == [h_pending]
with db.as_user(2):
    assert [d["service"] for d in T.list_services()["dienste"]] == ["post", "schule"]
    assert db.service("post").label == "Anna Post" and db.service("post").password == "pw-Anna Post"      # gleicher Name, eigenes Konto
    assert db.service(h_firma) is None and db.service("firma") is None
    fails(lambda: T.mail_folders("firma"), "gibt es nicht. Vorhanden: post, schule")
    assert T.pending_list()["offen"] == []
    fails(lambda: T.action_confirm(h_pending), "Unbekannte Aktion")
    fails(lambda: T.action_cancel(h_pending), "Unbekannte Aktion")
    fails(lambda: T.action_undo(h_log), "nichts rückgängig")
    # Mias ausgeschöpfte Sendegrenze gilt nicht für Anna: ihre Sendung scheitert erst am (nicht vorhandenen) Mailserver
    a_send = actions.create("mail_send", "post", {"to": ["x@example.org"], "subject": "s", "body": "b"}, "Annas Mail")["action_id"]
    try:
        actions.execute(a_send, "chat"); raise SystemExit("Senden ohne Server?")
    except actions.ActionError as e:
        raise SystemExit("Fremde Sendegrenze greift: " + str(e)) if "Sendegrenze" in str(e) else None
    except Exception:
        pass
    assert db.one("SELECT COUNT(*) c FROM audit WHERE user_id=2 AND tool='mail_send' AND ok=0")["c"] == 1
with db.as_user(1):
    assert db.one("SELECT status FROM pending WHERE id=?", (h_pending,))["status"] == "offen"           # unberührt
    assert db.one("SELECT undone FROM audit WHERE id=?", (h_log,))["undone"] == 0
    h_send = actions.create("mail_send", "firma", {"to": ["x@example.org"], "subject": "s", "body": "b"}, "Mias elfte")["action_id"]
    try:
        actions.execute(h_send, "chat"); raise SystemExit("Sendegrenze greift nicht")
    except actions.ActionError as e:
        assert "Sendegrenze" in str(e), e
    db.x("DELETE FROM audit WHERE tool='mail_send' AND user_id=1")
# Zwischenspeicher der Nextcloud-Apps: ein Treffer verlangt dieselben Zugangsdaten
p1 = ncapps.Planner("https://nc.example", "mia", "richtig"); p2 = ncapps.Planner("https://nc.example", "mia", "geraten")
ncapps._PLAN_CACHE[p1._key()] = (time.time(), {"courses": [{"id": 1, "name": "geheim"}]})
assert p1.courses()[0]["name"] == "geheim" and p1._key() != p2._key() and ncapps._PLAN_CACHE.get(p2._key()) is None
print("Trennung an Werkzeugen, Freigaben, Rückgängig, Grenzen, Zwischenspeicher: ok")

# ---------- Trennung über Weboberfläche und OAuth/MCP ----------
db.conn().close(); db._conn = None        # der Test liest später neben dem Server mit
proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "hub.app:app", "--port", "8771", "--log-level", "warning"], cwd=ROOT)
B = "http://localhost:8771"
csrf = lambda html: re.search(r'name="csrf" value="([^"]+)"', html)[1]
code = lambda sec: crypto.totp_code(sec, int(time.time()) // 30)
SEC = {}

def login(name, pw, expect_totp_setup=False):
    s = requests.Session()
    data = {"csrf": csrf(s.get(B + "/login").text), "username": name, "password": pw}
    if name in SEC:
        time.sleep(max(0, 30 - time.time() % 30 + 0.2)) if SEC.get(name + ":used") == int(time.time()) // 30 else None
        data["code"] = code(SEC[name]); SEC[name + ":used"] = int(time.time()) // 30
    r = s.post(B + "/login", data=data)
    if expect_totp_setup:
        assert r.url.endswith("/totp"), (r.url, r.status_code)
        assert s.get(B + "/log").url.endswith("/totp") and s.get(B + "/services/new?kind=mail").url.endswith("/totp")   # ohne 2FA nichts
        r = s.get(B + "/totp")
        SEC[name] = re.search(r"<code>([A-Z2-7]+)</code>", r.text)[1]
        r = s.post(B + "/totp", data={"csrf": csrf(r.text), "code": code(SEC[name])}); SEC[name + ":used"] = int(time.time()) // 30
    assert "Zugriff durch Claude" in r.text, (name, r.url, r.status_code)
    return s

try:
    for _ in range(50):
        try:
            if requests.get(B + "/healthz", timeout=1).ok: break
        except Exception:
            time.sleep(0.2)
    sh = login("mia", PW1, True); sa = login("anna", PW2, True)
    home_h, home_a = sh.get(B + "/").text, sa.get(B + "/").text
    assert "Mia Firma" in home_h and "Anna" not in home_h and "Mias Löschung" in home_h and 'href="/users"' in home_h
    assert "Anna Schule" in home_a and "Mia" not in home_a and 'href="/users"' not in home_a
    # fremde Dienste, Protokoll, Freigaben, Rückgängig
    r = sa.get(B + f"/services/{h_firma}"); assert "Dienst nicht gefunden" in r.text and "Mia" not in r.text
    assert "Anna Post" in sa.get(B + f"/services/{a_post}").text
    r = sa.post(B + f"/services/{h_firma}", data={"csrf": csrf(home_a), "action": "delete"}); assert "Dienst nicht gefunden" in r.text
    log_a = sa.get(B + "/log").text; assert "Mias" not in log_a and "mail_send" in log_a and "Zwei-Faktor-Anmeldung eingerichtet" in log_a
    assert "Mias Verschiebung" in sh.get(B + "/log").text
    r = sa.post(B + f"/undo/{h_log}", data={"csrf": csrf(home_a)}); assert "nichts rückgängig" in r.text
    r = sa.post(B + f"/pending/{h_pending}", data={"csrf": csrf(home_a), "action": "approve"}); assert "Unbekannte Aktion" in r.text
    r = sa.post(B + f"/pending/{h_pending}", data={"csrf": csrf(home_a), "action": "reject"}); assert "Unbekannte Aktion" in r.text
    assert sa.get(B + "/users").status_code == 403
    assert sa.post(B + "/users", data={"csrf": csrf(home_a), "action": "invite", "username": "eve"}).status_code == 403
    # Anmeldung verrät nicht, welche Konten es gibt
    x = requests.Session()
    r1 = x.post(B + "/login", data={"csrf": csrf(x.get(B + "/login").text), "username": "gibtsnicht", "password": "irgendwas-langes"})
    r2 = x.post(B + "/login", data={"csrf": csrf(x.get(B + "/login").text), "username": "anna", "password": "falsch-falsch-falsch"})
    strip = lambda t: re.sub(r'value="[^"]+"', "", t)
    assert r1.status_code == r2.status_code == 401 and strip(r1.text) == strip(r2.text)
    # richtiges Passwort ohne Code reicht nicht mehr
    r = x.post(B + "/login", data={"csrf": csrf(x.get(B + "/login").text), "username": "anna", "password": PW2}); assert r.status_code == 401

    # OAuth: jedes Konto bekommt Token nur für sich
    meta = requests.get(B + "/.well-known/oauth-authorization-server").json()
    reg = requests.post(meta["registration_endpoint"], json={"redirect_uris": ["http://localhost:9999/cb"], "client_name": "Claude-Test",
                        "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
    cid = reg.json()["client_id"]
    ver = base64.urlsafe_b64encode(os.urandom(40)).decode().rstrip("=")
    chal = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")
    def connect(sess, account):
        q = {"response_type": "code", "client_id": cid, "redirect_uri": "http://localhost:9999/cb", "code_challenge": chal,
             "code_challenge_method": "S256", "state": "st", "scope": "hub", "resource": B + "/mcp"}
        r = sess.get(meta["authorization_endpoint"], params=q)
        assert f"<strong>{account}</strong>" in r.text, r.text[:400]              # die Seite sagt, welches Konto verbunden wird
        r = sess.post(r.url, data={"csrf": csrf(r.text), "action": "approve"}, allow_redirects=False)
        cb = parse_qs(urlparse(r.headers["location"]).query)
        t = requests.post(meta["token_endpoint"], data={"grant_type": "authorization_code", "code": cb["code"][0],
                          "redirect_uri": "http://localhost:9999/cb", "client_id": cid, "code_verifier": ver})
        assert t.status_code == 200, t.text
        return t.json()
    th, ta = connect(sh, "mia"), connect(sa, "anna")
    def rpc(tok, method, params=None):
        h = {"Authorization": "Bearer " + tok["access_token"], "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        return requests.post(B + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers=h)
    def call(tok, name, **args):
        r = rpc(tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return r.get("isError", False), r["content"][0]["text"]
    err, text = call(th, "list_services"); assert not err and "Mia Firma" in text and "Anna" not in text
    err, text = call(ta, "list_services"); assert not err and "Anna Schule" in text and "Mia" not in text
    err, text = call(ta, "mail_folders", service="firma"); assert err and "gibt es nicht. Vorhanden: post, schule" in text
    err, text = call(ta, "action_confirm", action_id=h_pending); assert err and "Unbekannte Aktion" in text
    err, text = call(ta, "action_undo", log_id=h_log); assert err and "nichts rückgängig" in text
    err, text = call(ta, "pending_list"); assert not err and "Mias" not in text
    err, text = call(th, "pending_list"); assert not err and "Mias Löschung" in text
    # viele Aufrufe beider Konten durcheinander: der Kontext rutscht nie zum anderen Konto
    import concurrent.futures
    def probe(i):
        tok, mine, other = (th, "Mia Firma", "Anna") if i % 2 else (ta, "Anna Schule", "Mia")
        err, text = call(tok, "list_services")
        return (not err) and mine in text and other not in text
    with concurrent.futures.ThreadPoolExecutor(16) as ex:
        assert all(ex.map(probe, range(120)))
    # Verbindungen: jede Seite zeigt nur die eigenen; Trennen fremder geht nicht
    gid_h = re.search(r'name="grant_id" value="([^"]+)"', sh.get(B + "/").text)[1]
    home_a = sa.get(B + "/").text
    assert gid_h not in home_a
    sa.post(B + "/settings", data={"csrf": csrf(home_a), "action": "revoke", "grant_id": gid_h}); assert rpc(th, "ping").status_code == 200
    # Annas Notschalter trifft nur Anna
    r = sa.post(B + "/settings", data={"csrf": csrf(home_a), "action": "lock"})
    assert "Gesperrt" in r.text and rpc(ta, "ping").status_code == 401 and rpc(th, "ping").status_code == 200
    assert requests.post(meta["token_endpoint"], data={"grant_type": "refresh_token", "refresh_token": ta["refresh_token"], "client_id": cid}).status_code == 400
    sa.post(B + "/settings", data={"csrf": csrf(sa.get(B + "/").text), "action": "unlock"}); ta = connect(sa, "anna")
    assert rpc(ta, "ping").status_code == 200
    # ein Erneuerungstoken bleibt beim Konto
    ta2 = requests.post(meta["token_endpoint"], data={"grant_type": "refresh_token", "refresh_token": ta["refresh_token"], "client_id": cid}).json()
    err, text = call(ta2, "list_services"); assert not err and "Anna Schule" in text and "Mia" not in text; ta = ta2
    print("Trennung in Weboberfläche und über OAuth/MCP, auch bei gleichzeitigen Aufrufen: ok")

    # ---------- Einladung ----------
    up = sh.get(B + "/users"); assert "anna" in up.text and "Anna Post" not in up.text and "mail_send" not in up.text   # Admin sieht nur Kontodaten
    r = sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "invite", "username": "Anna"}); assert r.status_code == 400 and "vergeben" in r.text
    r = sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "invite", "username": "x y"}); assert r.status_code == 400
    r = sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "invite", "username": "Clara"})
    link = re.search(r"<pre>(http[^<]+)</pre>", r.text)[1]; assert link.startswith(B + "/invite/")
    assert link.split("/")[-1] not in sh.get(B + "/users").text                                # Link wird nur einmal gezeigt
    assert db.one("SELECT hash FROM invites WHERE username='clara'")["hash"] != link.split("/")[-1]      # gespeichert ist nur der Hash
    g = requests.Session(); r = g.get(link); assert "<strong>clara</strong>" in r.text
    assert g.post(link, data={"csrf": csrf(r.text), "password": "kurz", "password2": "kurz"}).status_code == 400
    assert g.post(link, data={"csrf": csrf(r.text), "password": "claras-langes-passwort", "password2": "anders-anders-anders"}).status_code == 400
    r = g.post(link, data={"csrf": csrf(r.text), "password": "claras-langes-passwort", "password2": "claras-langes-passwort"})
    assert r.url.endswith("/login") and requests.get(link).status_code == 400                 # einmal benutzbar
    sc = login("clara", "claras-langes-passwort", True)
    hc = sc.get(B + "/").text; assert "Mia" not in hc and "Anna" not in hc and sc.get(B + "/users").status_code == 403
    assert db.one("SELECT is_admin FROM users WHERE username='clara'")["is_admin"] == 0
    assert requests.get(B + "/invite/" + "x" * 32).status_code == 400

    # ---------- Eigenes Konto ----------
    acc = sc.get(B + "/account")
    assert sc.post(B + "/account", data={"csrf": csrf(acc.text), "action": "rename", "username": "mia"}).status_code == 400
    r = sc.post(B + "/account", data={"csrf": csrf(acc.text), "action": "rename", "username": "clara.m"}); assert "geändert" in r.text
    assert sc.post(B + "/account", data={"csrf": csrf(acc.text), "action": "password", "current": "falsch", "password": "neues-langes-passwort", "password2": "neues-langes-passwort"}).status_code == 400
    SEC["clara.m"], SEC["clara.m:used"] = SEC["clara"], SEC["clara:used"]
    sc2 = login("clara.m", "claras-langes-passwort")                                           # zweite Anmeldung desselben Kontos
    r = sc.post(B + "/account", data={"csrf": csrf(acc.text), "action": "password", "current": "claras-langes-passwort", "password": "neues-langes-passwort", "password2": "neues-langes-passwort"})
    assert "Passwort geändert" in r.text and "Zugriff durch Claude" in sc.get(B + "/").text
    assert "/login" in sc2.get(B + "/").url                                                    # andere Anmeldung ist beendet

    # ---------- Admin: zurücksetzen, sperren, löschen ----------
    up = sh.get(B + "/users"); aid = db.one("SELECT id FROM users WHERE username='anna'")["id"]; cidu = db.one("SELECT id FROM users WHERE username='clara.m'")["id"]
    for what in ("deactivate", "delete", "demote"):                                            # sich selbst bzw. den letzten Admin: nein
        assert sh.post(B + "/users", data={"csrf": csrf(up.text), "action": what, "user_id": "1", "confirm": "mia"}).status_code == 400
    r = sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "reset", "user_id": str(aid)})
    rlink = re.search(r"<pre>(http[^<]+)</pre>", r.text)[1]
    assert "Zugriff durch Claude" in sa.get(B + "/").text                                      # bis der Link benutzt wird, bleibt alles wie es ist
    g = requests.Session(); r = g.get(rlink); assert "Zugang neu einrichten" in r.text
    r = g.post(rlink, data={"csrf": csrf(r.text), "password": "annas-neues-passwort", "password2": "annas-neues-passwort"})
    assert "/login" in sa.get(B + "/").url                                                     # alte Sitzung beendet
    del SEC["anna"]; sa = login("anna", "annas-neues-passwort", True)
    assert "Anna Schule" in sa.get(B + "/").text and "Zurücksetzen des Zugangs" in sa.get(B + "/log").text   # Dienste bleiben, Vorgang steht in ihrem Protokoll
    assert rpc(ta, "ping").status_code == 200                                                  # Claude-Verbindung bleibt bestehen
    r = sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "deactivate", "user_id": str(aid)})
    assert "gesperrt" in r.text and rpc(ta, "ping").status_code == 401 and "/login" in sa.get(B + "/").url
    x = requests.Session(); r = x.post(B + "/login", data={"csrf": csrf(x.get(B + "/login").text), "username": "anna", "password": "annas-neues-passwort", "code": code(SEC["anna"])})
    assert r.status_code == 401
    sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "activate", "user_id": str(aid)})
    r = sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "delete", "user_id": str(aid), "confirm": "falsch"}); assert r.status_code == 400
    assert db.one("SELECT COUNT(*) c FROM services WHERE user_id=?", (aid,))["c"] == 2
    r = sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "delete", "user_id": str(aid), "confirm": "Anna"}); assert "gelöscht" in r.text
    for table in ("services", "audit", "pending", "oauth_tokens"):
        assert db.one(f"SELECT COUNT(*) c FROM {table} WHERE user_id=?", (aid,))["c"] == 0, table
    assert db.user_by_name("anna") is None and db.one("SELECT COUNT(*) c FROM services WHERE user_id=1")["c"] == 2
    err, text = call(th, "list_services"); assert not err and "Mia Firma" in text
    # zweiter Admin, dann darf der erste herabgestuft werden
    sh.post(B + "/users", data={"csrf": csrf(up.text), "action": "promote", "user_id": str(cidu)})
    assert sc.get(B + "/users").status_code == 200
    assert sc.post(B + "/users", data={"csrf": csrf(sc.get(B + "/users").text), "action": "demote", "user_id": "1"}).status_code == 200
    assert sh.get(B + "/users").status_code == 403
    print("Einladung, eigenes Konto, Zurücksetzen, Sperren, Löschen, Admin-Regeln: ok")
finally:
    proc.terminate()
