"""Verschlüsselung der Zugangsdaten, Passwort-Hash, TOTP, Token-Hash."""
import base64
import hashlib
import hmac
import os
import secrets
import struct
import time

from cryptography.fernet import Fernet

from . import config

_fernet = None


def _f() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = Fernet(config.MASTER_KEY.encode())
    return _fernet


def enc(text: str) -> str:
    return _f().encrypt(text.encode()).decode()


def dec(token: str) -> str:
    return _f().decrypt(token.encode()).decode()


def hash_pw(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, s, h = stored.split("$")
        salt, want = base64.b64decode(s), base64.b64decode(h)
        got = hashlib.scrypt(pw.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26, dklen=32)
        return hmac.compare_digest(got, want)
    except Exception:
        return False


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def tok_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- TOTP (RFC 6238, SHA-1, 6 Stellen, 30 Sekunden) ---

def totp_new() -> str:
    return base64.b32encode(os.urandom(20)).decode()


def totp_code(secret: str, counter: int) -> str:
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    num = struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF
    return f"{num % 1_000_000:06d}"


def totp_verify(secret: str, code: str, last_counter: int = 0):
    """Gibt den Zähler des gültigen Codes zurück, sonst None. Jeder Code gilt nur einmal."""
    code = (code or "").replace(" ", "")
    now = int(time.time()) // 30
    for c in (now - 1, now, now + 1):
        if c > last_counter and hmac.compare_digest(totp_code(secret, c), code):
            return c
    return None


def totp_uri(secret: str, account: str, issuer: str = "MCP-Hub") -> str:
    from urllib.parse import quote
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}"
