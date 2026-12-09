"""Baut die Anwendung zusammen: MCP-Endpunkt, OAuth, Weboberfläche."""
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.sessions import SessionMiddleware

from . import config

config.check()

from . import db  # noqa: E402
from .tools import mcp  # noqa: E402
from . import web  # noqa: E402,F401  (registriert die Seiten)

db.conn()

HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy",
     b"default-src 'none'; style-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'"),
]
if config.SECURE:
    HEADERS.append((b"strict-transport-security", b"max-age=31536000"))


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def wrapped(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [h for h in HEADERS if h[0] not in have]
            await send(message)

        await self.app(scope, receive, wrapped)


# Der Endpunkt ist öffentlich und durch OAuth-Token geschützt; die Host-Prüfung des SDK ist für
# lokale Server gedacht und bleibt deshalb aus.
app = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
app.add_middleware(SessionMiddleware, secret_key=config.SESSION_SECRET, session_cookie="hub_session",
                   max_age=config.SESSION_TTL, same_site="lax", https_only=config.SECURE)
app.add_middleware(SecurityHeaders)
