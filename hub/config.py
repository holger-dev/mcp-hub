"""Konfiguration aus Umgebungsvariablen (.env)."""
import os

VERSION = "3.3"

BASE_URL = os.environ.get("HUB_BASE_URL", "http://localhost:8000").rstrip("/")
DATA_DIR = os.environ.get("HUB_DATA_DIR", "./data")
MASTER_KEY = os.environ.get("HUB_MASTER_KEY", "")          # Fernet-Schlüssel für Zugangsdaten
SESSION_SECRET = os.environ.get("HUB_SESSION_SECRET", "")  # Signatur der Login-Cookies
DEFAULT_TZ = os.environ.get("HUB_TIMEZONE", "Europe/Berlin")
# Benutzername, den das bisherige Konto beim Umstieg von 2.x auf Konten bekommt (danach änderbar).
ADMIN_USER = os.environ.get("HUB_ADMIN_USER", "admin")

# Nur diese OAuth-Rückruf-Adressen dürfen sich als Client registrieren (Claude).
ALLOWED_REDIRECTS = [
    u.strip()
    for u in os.environ.get(
        "HUB_ALLOWED_REDIRECTS",
        "https://claude.ai/api/mcp/auth_callback,https://claude.com/api/mcp/auth_callback",
    ).split(",")
    if u.strip()
]

ACCESS_TTL = 3600                 # Zugriffstoken: 1 Stunde
REFRESH_TTL = 30 * 24 * 3600      # Erneuerungstoken: 30 Tage, wird bei jeder Nutzung gewechselt
SESSION_TTL = 12 * 3600           # Web-Login: 12 Stunden
PENDING_TTL_CHAT = 30 * 60        # Freigabe im Chat: 30 Minuten gültig
PENDING_TTL_WEB = 24 * 3600       # Freigabe in der Weboberfläche: 24 Stunden gültig
BULK_LIMIT = 50                   # ab so vielen Mails braucht Verschieben eine Freigabe
TICKET_REPLY_LIMIT_PER_HOUR = 30   # höchstens so viele Ticket-Antworten pro Stunde
SEND_LIMIT_PER_HOUR = 10          # höchstens so viele gesendete Mails pro Stunde
INVITE_TTL = 3 * 24 * 3600        # Einladungs- und Rücksetz-Links: 3 Tage gültig, einmal verwendbar
AUDIT_DAYS = 90                   # Protokoll wird so lange aufbewahrt

SECURE = BASE_URL.startswith("https://")


def check():
    missing = [n for n, v in (("HUB_MASTER_KEY", MASTER_KEY), ("HUB_SESSION_SECRET", SESSION_SECRET)) if not v]
    if missing:
        raise SystemExit("Fehlende Umgebungsvariablen: " + ", ".join(missing))
