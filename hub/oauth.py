"""OAuth-2.1-Anbieter für die Claude-Anbindung (Speicherung in SQLite, Token nur als Hash)."""
import json
import time

from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, RefreshToken, RegistrationError, TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import config, crypto, db

SCOPE = "hub"
MAX_CLIENTS = 30


class Provider:
    async def get_client(self, client_id: str):
        row = db.one("SELECT data FROM oauth_clients WHERE client_id=?", (client_id,))
        return OAuthClientInformationFull.model_validate_json(row["data"]) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if not uris or any(u not in config.ALLOWED_REDIRECTS for u in uris):
            raise RegistrationError("invalid_redirect_uri", "Diese Rückruf-Adresse ist hier nicht zugelassen.")
        # Registrierungen ohne je erteilte Freigabe räumen wir weg, damit niemand die Tabelle füllen kann.
        db.x("DELETE FROM oauth_clients WHERE ts < ? AND client_id NOT IN (SELECT client_id FROM oauth_tokens)",
             (time.time() - 3600,))
        if db.one("SELECT COUNT(*) c FROM oauth_clients")["c"] >= MAX_CLIENTS:
            raise RegistrationError("invalid_client_metadata", "Zu viele registrierte Clients.")
        db.x("INSERT INTO oauth_clients(client_id,data,ts) VALUES(?,?,?)",
             (client_info.client_id, client_info.model_dump_json(), time.time()))

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        rid = crypto.new_token(24)
        db.x("DELETE FROM oauth_requests WHERE ts < ?", (time.time() - 900,))
        db.x("INSERT INTO oauth_requests(id,client_id,params,ts) VALUES(?,?,?,?)",
             (rid, client.client_id, params.model_dump_json(), time.time()))
        return f"{config.BASE_URL}/consent?req={rid}"

    async def load_authorization_code(self, client, authorization_code: str):
        row = db.one("SELECT data, expires FROM oauth_codes WHERE code=?", (crypto.tok_hash(authorization_code),))
        if not row or row["expires"] < time.time():
            return None
        code = AuthorizationCode.model_validate_json(row["data"])
        return code if code.client_id == client.client_id else None

    def _issue(self, user_id: int, client_id: str, scopes: list, resource, grant_id=None) -> OAuthToken:
        grant_id = grant_id or crypto.new_token(9)
        access, refresh, now = crypto.new_token(), crypto.new_token(), time.time()
        for tok, kind, ttl in ((access, "access", config.ACCESS_TTL), (refresh, "refresh", config.REFRESH_TTL)):
            db.x("INSERT INTO oauth_tokens(hash,user_id,kind,client_id,grant_id,scopes,resource,expires,ts) VALUES(?,?,?,?,?,?,?,?,?)",
                 (crypto.tok_hash(tok), int(user_id), kind, client_id, grant_id, " ".join(scopes), resource, now + ttl, now))
        db.x("DELETE FROM oauth_tokens WHERE expires < ?", (now,))
        return OAuthToken(access_token=access, expires_in=config.ACCESS_TTL, scope=" ".join(scopes),
                          refresh_token=refresh)

    async def exchange_authorization_code(self, client, authorization_code: AuthorizationCode) -> OAuthToken:
        # Ein Code gilt genau einmal.
        db.x("DELETE FROM oauth_codes WHERE code=?", (crypto.tok_hash(authorization_code.code),))
        user_id = _user_ok(authorization_code.subject)
        if user_id is None:
            raise TokenError("invalid_grant", "Zugriff ist gesperrt.")
        return self._issue(user_id, client.client_id, authorization_code.scopes, authorization_code.resource)

    def _token(self, token: str, kind: str):
        row = db.one("SELECT * FROM oauth_tokens WHERE hash=? AND kind=?", (crypto.tok_hash(token), kind))
        if not row or row["expires"] < time.time() or _user_ok(row["user_id"]) is None:
            return None
        return row

    async def load_refresh_token(self, client, refresh_token: str):
        row = self._token(refresh_token, "refresh")
        if not row or row["client_id"] != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=row["client_id"], scopes=row["scopes"].split(),
                            expires_at=int(row["expires"]), resource=row["resource"])

    async def exchange_refresh_token(self, client, refresh_token: RefreshToken, scopes: list) -> OAuthToken:
        row = db.one("SELECT * FROM oauth_tokens WHERE hash=? AND kind='refresh'", (crypto.tok_hash(refresh_token.token),))
        if not row or row["client_id"] != client.client_id or _user_ok(row["user_id"]) is None:
            raise TokenError("invalid_grant", "Unbekanntes Token.")
        db.x("DELETE FROM oauth_tokens WHERE grant_id=?", (row["grant_id"],))  # Wechsel: alte Token verfallen
        return self._issue(row["user_id"], client.client_id, refresh_token.scopes, refresh_token.resource, row["grant_id"])

    async def load_access_token(self, token: str):
        row = self._token(token, "access")
        if not row:
            return None
        # subject trägt das Konto: daraus setzt der Werkzeugaufruf seinen Kontext.
        return AccessToken(token=token, client_id=row["client_id"], scopes=row["scopes"].split(),
                           expires_at=int(row["expires"]), resource=row["resource"], subject=str(row["user_id"]))

    async def revoke_token(self, token) -> None:
        row = db.one("SELECT grant_id FROM oauth_tokens WHERE hash=?", (crypto.tok_hash(token.token),))
        if row:
            db.x("DELETE FROM oauth_tokens WHERE grant_id=?", (row["grant_id"],))


def _user_ok(user_id):
    """Kontonummer, wenn das Konto existiert, aktiv ist und Claude nicht gesperrt hat; sonst None."""
    try:
        u = db.user(int(user_id))
    except (TypeError, ValueError):
        return None
    return u["id"] if u and u["active"] and u["claude_enabled"] else None


def approve(request_id: str, user_id: int) -> str:
    """Nach Zustimmung in der Weboberfläche: Code für genau dieses Konto erzeugen, Rücksprung-Adresse liefern."""
    from mcp.server.auth.provider import construct_redirect_uri
    row = db.one("SELECT * FROM oauth_requests WHERE id=?", (request_id,))
    if not row or time.time() - row["ts"] > 900:
        raise ValueError("Anfrage abgelaufen. Bitte die Verbindung in Claude neu starten.")
    db.x("DELETE FROM oauth_requests WHERE id=?", (request_id,))
    params = AuthorizationParams.model_validate_json(row["params"])
    code = crypto.new_token()
    data = AuthorizationCode(
        code=code, scopes=params.scopes or [SCOPE], expires_at=time.time() + 300, client_id=row["client_id"],
        code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
        redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly, resource=params.resource,
        subject=str(int(user_id)))
    db.x("INSERT INTO oauth_codes(code,data,expires) VALUES(?,?,?)",
         (crypto.tok_hash(code), data.model_dump_json(), data.expires_at))
    return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)


def deny(request_id: str) -> str:
    from mcp.server.auth.provider import construct_redirect_uri
    row = db.one("SELECT * FROM oauth_requests WHERE id=?", (request_id,))
    if not row:
        raise ValueError("Anfrage abgelaufen.")
    db.x("DELETE FROM oauth_requests WHERE id=?", (request_id,))
    params = AuthorizationParams.model_validate_json(row["params"])
    return construct_redirect_uri(str(params.redirect_uri), error="access_denied", state=params.state)


def pending_request(request_id: str):
    row = db.one("SELECT * FROM oauth_requests WHERE id=?", (request_id,))
    if not row or time.time() - row["ts"] > 900:
        return None
    client = db.one("SELECT data FROM oauth_clients WHERE client_id=?", (row["client_id"],))
    info = json.loads(client["data"]) if client else {}
    params = json.loads(row["params"])
    return {"client_name": info.get("client_name") or "Unbenannter Client", "redirect_uri": params["redirect_uri"]}


def grants(user_id: int) -> list:
    rows = db.q("SELECT t.grant_id, t.client_id, MIN(t.ts) first, MAX(t.ts) last, c.data FROM oauth_tokens t "
                "LEFT JOIN oauth_clients c ON c.client_id=t.client_id WHERE t.user_id=? GROUP BY t.grant_id ORDER BY last DESC",
                (int(user_id),))
    return [{"grant_id": r["grant_id"], "client": (json.loads(r["data"]).get("client_name") if r["data"] else None)
             or r["client_id"][:8], "first": r["first"], "last": r["last"]} for r in rows]


def revoke_grant(grant_id: str, user_id: int):
    db.x("DELETE FROM oauth_tokens WHERE grant_id=? AND user_id=?", (grant_id, int(user_id)))


def revoke_all(user_id=None):
    """Trennt alle Claude-Verbindungen eines Kontos (ohne Angabe: aller Konten, nur für die Kommandozeile)."""
    if user_id is None:
        db.x("DELETE FROM oauth_tokens")
        db.x("DELETE FROM oauth_codes")
    else:
        db.x("DELETE FROM oauth_tokens WHERE user_id=?", (int(user_id),))
