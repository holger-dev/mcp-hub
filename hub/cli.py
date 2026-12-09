"""Verwaltung auf der Kommandozeile:
  python -m hub.cli users                      Konten auflisten
  python -m hub.cli create-admin <name>        Admin-Konto anlegen (fragt nach dem Passwort)
  python -m hub.cli set-password <name>        Passwort eines Kontos neu setzen
  python -m hub.cli reset-totp <name>          Zwei-Faktor eines Kontos zurücksetzen
  python -m hub.cli lock [<name>]              Claude-Zugriff sperren und Verbindungen trennen (ohne Name: alle Konten)
  python -m hub.cli needs-setup                Endet mit 0, wenn noch kein Konto mit Passwort existiert"""
import getpass
import re
import sys
import time

from . import config, crypto, db, oauth


def ask_password() -> str:
    pw = getpass.getpass("Neues Passwort (mind. 12 Zeichen): ")
    if len(pw) < 12:
        raise SystemExit("Zu kurz.")
    if pw != getpass.getpass("Wiederholen: "):
        raise SystemExit("Stimmt nicht überein.")
    return crypto.hash_pw(pw)


def find(name: str):
    u = db.user_by_name(name)
    if not u:
        raise SystemExit(f"Konto '{name}' gibt es nicht. Vorhanden: " + ", ".join(r["username"] for r in db.users()))
    return u


def main():
    config.check()
    db.conn()
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    arg = sys.argv[2].strip().lower() if len(sys.argv) > 2 else ""
    if cmd == "users":
        for u in db.users():
            print(f"{u['username']:<24} {'Admin' if u['is_admin'] else 'Konto':<6} {'aktiv' if u['active'] else 'gesperrt':<9} "
                  f"2FA {'ja' if u['totp_secret'] else 'nein':<5} Dienste {u['n_services']}")
    elif cmd == "needs-setup":
        raise SystemExit(0 if not db.one("SELECT 1 FROM users WHERE pw_hash IS NOT NULL") else 1)
    elif cmd == "create-admin" and arg:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,31}", arg):
            raise SystemExit("Benutzername: 3 bis 32 Zeichen aus a-z, 0-9, Punkt, Bindestrich, Unterstrich.")
        existing = db.user_by_name(arg)
        pw = ask_password()
        if existing:
            db.set_user_field(existing["id"], pw_hash=pw, is_admin=1, active=1, session_epoch=existing["session_epoch"] + 1)
        else:
            db.x("INSERT INTO users(username,pw_hash,is_admin,created) VALUES(?,?,1,?)", (arg, pw, time.time()))
        print(f"Admin-Konto '{arg}' ist bereit.")
    elif cmd == "set-password" and arg:
        u = find(arg)
        db.set_user_field(u["id"], pw_hash=ask_password(), session_epoch=u["session_epoch"] + 1)
        db.audit("konto", "", "Passwort über die Kommandozeile neu gesetzt", user_id=u["id"])
        print("Passwort gesetzt.")
    elif cmd == "reset-totp" and arg:
        u = find(arg)
        db.set_user_field(u["id"], totp_secret=None, totp_last=0, session_epoch=u["session_epoch"] + 1)
        db.audit("konto", "", "Zwei-Faktor über die Kommandozeile zurückgesetzt", user_id=u["id"])
        print("Zwei-Faktor zurückgesetzt. Beim nächsten Login neu einrichten.")
    elif cmd == "lock":
        if arg:
            u = find(arg)
            db.set_user_field(u["id"], claude_enabled=0)
            oauth.revoke_all(u["id"])
            print(f"Claude-Zugriff für '{u['username']}' gesperrt, Verbindungen getrennt.")
        else:
            db.x("UPDATE users SET claude_enabled=0")
            oauth.revoke_all()
            print("Claude-Zugriff für alle Konten gesperrt, alle Verbindungen getrennt.")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
