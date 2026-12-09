"""Prüft das Werkzeug heartbeat gegen einen Test-Kuma.  Aufruf:  python tests/test_kuma.py"""
import json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from cryptography.fernet import Fernet
os.environ.update(HUB_MASTER_KEY=Fernet.generate_key().decode(), HUB_SESSION_SECRET="x" * 40,
                  HUB_DATA_DIR=tempfile.mkdtemp(), HUB_BASE_URL="http://localhost:8765")
from hub import crypto, db, kuma, tools as T, web

PUSHES = []
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/entry-page":
            body = {"type": "entryPage"}
        elif u.path.startswith("/api/push/"):
            tok = u.path.rsplit("/", 1)[1]
            q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
            body = {"ok": tok in ("tokMail1", "tokStand2")}
            if body["ok"]: PUSHES.append((tok, q.get("status"), q.get("msg")))
            else: body["msg"] = "Monitor not found or not active."
        else:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(data)
srv = ThreadingHTTPServer(("127.0.0.1", 8799), H); threading.Thread(target=srv.serve_forever, daemon=True).start()

assert kuma.parse_tokens("mailcheck=tokMail1\nStandup = https://k.example/api/push/tokStand2?status=up&msg=OK") == \
    {"mailcheck": "tokMail1", "standup": "tokStand2"}
for bad in ("", "ohne-gleich", "a b=xyz12", "x=?"):
    try: kuma.parse_tokens(bad); raise SystemExit(f"nicht erkannt: {bad!r}")
    except kuma.KumaError: pass

db.x("INSERT INTO users(id,username,is_admin,created) VALUES(1,'mia',1,?)", (time.time(),))
db.set_user(1)
cfg = {"base_url": "http://127.0.0.1:8799", "username": "push"}
secret = "mailcheck=tokMail1\nstandup=tokStand2\nweg=tokWeg99"
assert "mailcheck, standup, weg" in web.run_test("kuma", cfg, secret) and cfg["names"] == ["mailcheck", "standup", "weg"]
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,'kuma','Kuma','kuma',?,?,1,1,0,0,?)",
     (json.dumps(cfg), crypto.enc(secret), time.time()))

ls = {d["service"]: d for d in T.list_services()["dienste"]}
assert ls["kuma"]["art"] == "heartbeat" and ls["kuma"]["namen"] == ["mailcheck", "standup", "weg"]
assert T.heartbeat("mailcheck")["meldung"] == "up"
assert T.heartbeat("Standup", status="down", msg="Deck  nicht\nerreichbar")["meldung"] == "down"
assert PUSHES == [("tokMail1", "up", ""), ("tokStand2", "down", "Deck nicht erreichbar")], PUSHES
for call in (lambda: T.heartbeat("gibtsnicht"), lambda: T.heartbeat("mailcheck", status="kaputt"),
             lambda: T.heartbeat("weg")):
    try: call(); raise SystemExit("Fehler nicht gemeldet")
    except Exception as e: assert "nicht gemeldet" not in str(e), e
db.x("UPDATE services SET p_organize=0 WHERE name='kuma'")
try: T.heartbeat("mailcheck"); raise SystemExit("abgeschaltet, aber gesendet")
except Exception as e: assert "organize" in str(e), e
assert len(PUSHES) == 2
print("Kuma-Lebenszeichen: ok")
