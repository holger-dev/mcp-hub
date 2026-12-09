"""Lebenszeichen an Uptime Kuma (Push-Monitore). Die Push-Tokens bleiben verschlüsselt im Hub."""
import re

import requests


class KumaError(Exception):
    pass


NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def parse_tokens(text: str) -> dict:
    """'mailcheck=abc123' je Zeile (oder durch Komma getrennt) -> {"mailcheck": "abc123"}.
    Statt des Tokens darf auch die ganze Push-Adresse aus Kuma stehen."""
    out = {}
    for part in re.split(r"[\n,;]+", text or ""):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise KumaError(f"Zeile '{part[:30]}' hat nicht die Form name=token.")
        name, token = (x.strip() for x in part.split("=", 1))
        m = re.search(r"/api/push/([A-Za-z0-9_-]+)", token)
        if m:
            token = m.group(1)
        name = name.lower()
        if not NAME.match(name):
            raise KumaError(f"Name '{name[:40]}' ist ungültig (klein, Ziffern, - oder _).")
        if not TOKEN.match(token):
            raise KumaError(f"Token für '{name}' ist ungültig.")
        out[name] = token
    if not out:
        raise KumaError("Mindestens ein Eintrag name=token ist nötig.")
    return out


class Kuma:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": "mcp-hub/3", "Accept": "application/json"})

    def reachable(self) -> str:
        try:
            r = self.s.get(self.base + "/api/entry-page", timeout=20)
        except requests.RequestException as e:
            raise KumaError(f"Kuma nicht erreichbar: {type(e).__name__}") from None
        if r.status_code >= 400:
            raise KumaError(f"Kuma meldet Status {r.status_code}.")
        return "Kuma erreichbar"

    def push(self, token: str, status: str, msg: str) -> dict:
        try:
            r = self.s.get(f"{self.base}/api/push/{token}", params={"status": status, "msg": msg, "ping": ""},
                           timeout=30)
        except requests.RequestException as e:
            raise KumaError(f"Kuma nicht erreichbar: {type(e).__name__}") from None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400 or not body.get("ok"):
            raise KumaError(f"Kuma hat das Lebenszeichen abgelehnt: {body.get('msg') or f'Status {r.status_code}'}")
        return body
