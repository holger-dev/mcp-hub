"""SQLite-Datenbank: Schema und kleine Helfer."""
import contextlib
import contextvars
import json
import os
import shutil
import sqlite3
import threading
import time

from . import config, crypto

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE, pw_hash TEXT,
  totp_secret TEXT, totp_last INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0, active INTEGER DEFAULT 1,
  claude_enabled INTEGER DEFAULT 1, confirm_web INTEGER DEFAULT 0, session_epoch INTEGER DEFAULT 0,
  created REAL, last_login REAL);
CREATE TABLE IF NOT EXISTS invites (
  hash TEXT PRIMARY KEY, kind TEXT NOT NULL, username TEXT, user_id INTEGER, is_admin INTEGER DEFAULT 0,
  expires REAL, created_by INTEGER, ts REAL);
CREATE TABLE IF NOT EXISTS services (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL,
  config TEXT NOT NULL, secret TEXT NOT NULL,
  p_read INTEGER DEFAULT 1, p_organize INTEGER DEFAULT 0, p_draft INTEGER DEFAULT 0, p_send INTEGER DEFAULT 0,
  created REAL, UNIQUE(user_id, name));
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, user_id INTEGER, ts REAL, tool TEXT, service TEXT, summary TEXT, ok INTEGER,
  undo TEXT, undone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS pending (
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, ts REAL, kind TEXT, service TEXT, params TEXT, preview TEXT,
  status TEXT DEFAULT 'offen', web INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS oauth_clients (client_id TEXT PRIMARY KEY, data TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS oauth_requests (id TEXT PRIMARY KEY, client_id TEXT, params TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS oauth_codes (code TEXT PRIMARY KEY, data TEXT, expires REAL);
CREATE TABLE IF NOT EXISTS oauth_tokens (
  hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT, client_id TEXT, grant_id TEXT, scopes TEXT,
  resource TEXT, expires REAL, ts REAL);
CREATE TABLE IF NOT EXISTS login_attempts (ts REAL, ip TEXT, ok INTEGER, username TEXT);
CREATE INDEX IF NOT EXISTS audit_user ON audit(user_id, id);
"""


def _cols(c, table: str) -> set:
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def _migrate_v2(c, path: str) -> None:
    """Hebt eine Ein-Nutzer-Datenbank (bis 2.x) auf Konten: alles Bisherige gehört danach dem ersten Konto."""
    if "services" not in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        return                                        # frische Installation
    if "user_id" in _cols(c, "services"):
        return                                        # schon umgestellt
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    backup = os.path.join(os.path.dirname(path), "hub-vor-3.0.sqlite3")
    if not os.path.exists(backup):
        shutil.copyfile(path, backup)
        os.chmod(backup, 0o600)
    old = {r[0]: r[1] for r in c.execute("SELECT k, v FROM settings")}
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("""CREATE TABLE users (
          id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE, pw_hash TEXT,
          totp_secret TEXT, totp_last INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0, active INTEGER DEFAULT 1,
          claude_enabled INTEGER DEFAULT 1, confirm_web INTEGER DEFAULT 0, session_epoch INTEGER DEFAULT 0,
          created REAL, last_login REAL)""")
        # Das bisherige Konto wird Nummer 1 und Admin, auch wenn noch kein Passwort gesetzt war: so bleiben
        # vorhandene Dienste immer einem Konto zugeordnet.
        c.execute("INSERT INTO users(id,username,pw_hash,totp_secret,totp_last,is_admin,claude_enabled,confirm_web,created) "
                  "VALUES(1,?,?,?,?,1,?,?,?)",
                  (config.ADMIN_USER, old.get("pw_hash"), old.get("totp_secret"), int(old.get("totp_last") or 0),
                   0 if old.get("claude_enabled") == "0" else 1, 1 if old.get("confirm_in_web") == "1" else 0, time.time()))
        c.execute("ALTER TABLE services RENAME TO services_v2")
        c.execute("""CREATE TABLE services (
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL,
          config TEXT NOT NULL, secret TEXT NOT NULL,
          p_read INTEGER DEFAULT 1, p_organize INTEGER DEFAULT 0, p_draft INTEGER DEFAULT 0, p_send INTEGER DEFAULT 0,
          created REAL, UNIQUE(user_id, name))""")
        c.execute("INSERT INTO services(id,user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) "
                  "SELECT id,1,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created FROM services_v2")
        c.execute("DROP TABLE services_v2")
        c.execute("ALTER TABLE audit ADD COLUMN user_id INTEGER")
        c.execute("UPDATE audit SET user_id=1")
        c.execute("ALTER TABLE pending ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        c.execute("ALTER TABLE oauth_tokens ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        c.execute("ALTER TABLE login_attempts ADD COLUMN username TEXT")
        c.execute("DELETE FROM oauth_codes")
        c.execute("DELETE FROM oauth_requests")
        c.execute("DELETE FROM settings WHERE k IN ('pw_hash','totp_secret','totp_last','claude_enabled','confirm_in_web')")
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise


def conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            path = os.path.join(config.DATA_DIR, "hub.sqlite3")
            c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            _migrate_v2(c, path)
            c.executescript(SCHEMA)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            c.execute("DELETE FROM audit WHERE ts < ?", (time.time() - config.AUDIT_DAYS * 86400,))
            _conn = c
        return _conn


def q(sql: str, params=()) -> list:
    with _lock:
        return conn().execute(sql, params).fetchall()


def one(sql: str, params=()):
    rows = q(sql, params)
    return rows[0] if rows else None


def x(sql: str, params=()) -> int:
    with _lock:
        cur = conn().execute(sql, params)
        return cur.lastrowid


def get(key: str, default=None):
    row = one("SELECT v FROM settings WHERE k=?", (key,))
    return row["v"] if row else default


def put(key: str, value) -> None:
    x("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(value)))


# --- Konten ---
# Jeder Zugriff auf Dienste, Protokoll und Freigaben gehört zu genau einem Konto. Das Konto steht in dieser
# Kontextvariable: die Weboberfläche setzt es aus der Sitzung, der MCP-Endpunkt aus dem Zugriffstoken.
# Ohne gesetztes Konto schlagen die Helfer unten fehl, statt Daten aller Konten zu liefern.

_user = contextvars.ContextVar("hub_user", default=None)


class NoUser(RuntimeError):
    pass


def set_user(user_id):
    return _user.set(int(user_id) if user_id is not None else None)


def reset_user(token) -> None:
    _user.reset(token)


@contextlib.contextmanager
def as_user(user_id):
    token = set_user(user_id)
    try:
        yield
    finally:
        _user.reset(token)


def uid() -> int:
    v = _user.get()
    if v is None:
        raise NoUser("Kein Konto im Kontext.")
    return v


def user(user_id=None):
    return one("SELECT * FROM users WHERE id=?", (uid() if user_id is None else int(user_id),))


def user_by_name(username: str):
    return one("SELECT * FROM users WHERE username=?", (str(username).strip(),))


def users() -> list:
    return q("SELECT u.*, (SELECT COUNT(*) FROM services s WHERE s.user_id=u.id) n_services, "
             "(SELECT COUNT(DISTINCT grant_id) FROM oauth_tokens t WHERE t.user_id=u.id) n_grants "
             "FROM users u ORDER BY u.username")


def set_user_field(user_id: int, **fields) -> None:
    allowed = {"username", "pw_hash", "totp_secret", "totp_last", "is_admin", "active", "claude_enabled",
               "confirm_web", "session_epoch", "last_login"}
    assert fields and set(fields) <= allowed, fields
    x("UPDATE users SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE id=?", (*fields.values(), int(user_id)))


def delete_user(user_id: int) -> None:
    """Entfernt ein Konto samt allem, was ihm gehört."""
    user_id = int(user_id)
    with _lock:
        c = conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            for table in ("services", "audit", "pending", "oauth_tokens"):
                c.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
            c.execute("DELETE FROM invites WHERE user_id=?", (user_id,))
            c.execute("DELETE FROM users WHERE id=?", (user_id,))
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise


def hub_enabled() -> bool:
    u = user()
    return bool(u and u["active"] and u["claude_enabled"])


def confirm_in_web() -> bool:
    u = user()
    return bool(u and u["confirm_web"])


# --- Dienste (immer nur die des Kontos im Kontext) ---

class Service:
    def __init__(self, row):
        self.id = row["id"]
        self.user_id = row["user_id"]
        self.name = row["name"]
        self.label = row["label"]
        self.kind = row["kind"]
        self.cfg = json.loads(row["config"])
        self._secret = row["secret"]
        self.perms = {p: bool(row["p_" + p]) for p in ("read", "organize", "draft", "send")}

    @property
    def password(self) -> str:
        return crypto.dec(self._secret)


def services() -> list:
    return [Service(r) for r in q("SELECT * FROM services WHERE user_id=? ORDER BY kind, name", (uid(),))]


def service(name_or_id):
    row = one("SELECT * FROM services WHERE user_id=? AND (name=? OR id=?)", (uid(), str(name_or_id), str(name_or_id)))
    return Service(row) if row else None


# --- Protokoll ---

def audit(tool: str, service: str, summary: str, ok: bool = True, undo=None, user_id=None) -> int:
    return x(
        "INSERT INTO audit(user_id,ts,tool,service,summary,ok,undo) VALUES(?,?,?,?,?,?,?)",
        (uid() if user_id is None else int(user_id), time.time(), tool, service or "", (summary or "")[:500],
         1 if ok else 0, crypto.enc(json.dumps(undo)) if undo else None),
    )
