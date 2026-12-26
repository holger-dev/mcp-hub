"""WordPress-Blog über die REST-Schnittstelle (wp-json/wp/v2), Anmeldung mit Anwendungspasswort."""
import base64
import html
import re

import requests


NEWSLETTER = "/mcp-hub/v1"


class BlogError(Exception):
    pass


class Blog:
    def __init__(self, base_url: str, user: str, app_password: str):
        self.base = base_url.rstrip("/")
        self.s = requests.Session()
        token = base64.b64encode(f"{user}:{app_password.replace(' ', '')}".encode()).decode()
        self.s.headers.update({"Authorization": "Basic " + token, "Accept": "application/json", "User-Agent": "mcp-hub/3"})

    def call(self, method: str, path: str, data=None, params=None, raw=None, headers=None, root="/wp/v2"):
        try:
            r = self.s.request(method, self.base + "/wp-json" + root + path, json=data, params=params, data=raw,
                               headers=headers, timeout=60, allow_redirects=False)
        except requests.RequestException as e:
            raise BlogError(f"Blog nicht erreichbar: {type(e).__name__}") from None
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code < 400 and body is not None:
            return body, r.headers
        code = (body or {}).get("code", "") if isinstance(body, dict) else ""
        msg = (body or {}).get("message", "") if isinstance(body, dict) else ""
        if root == NEWSLETTER:
            if code == "rest_no_route":
                raise BlogError("Im Blog fehlt das Plugin 'MCP-Hub für MailPoet' oder es ist ausgeschaltet. Es liegt im "
                                "Hub-Repo unter wordpress-plugin/ und wird einmal im Blog installiert.")
            if r.status_code == 403 and code == "rest_forbidden":
                raise BlogError("Der Blog-Benutzer darf in MailPoet keine E-Mails verwalten.")
            if code == "mcp_hub_mailpoet":
                raise BlogError(html.unescape(msg))
        if r.status_code == 401 or code in ("incorrect_password", "invalid_username", "rest_not_logged_in"):
            raise BlogError("Anmeldung abgelehnt: Benutzername oder Anwendungspasswort stimmt nicht, "
                            "oder ein Sicherheits-Plugin blockiert Anwendungspasswörter.")
        if r.status_code == 403 or code.startswith("rest_cannot"):
            raise BlogError("Das darf der Blog-Benutzer nicht (Rolle Autor: nur eigene Beiträge, keine neuen Kategorien). "
                            + html.unescape(msg))
        if r.status_code == 404:
            raise BlogError("Im Blog nicht gefunden" + (f": {html.unescape(msg)}" if msg else ".")
                            + " Liegt unter der Adresse ein WordPress mit eingeschalteter REST-Schnittstelle?")
        if r.status_code in (301, 302, 307, 308):
            raise BlogError("Der Blog leitet die Schnittstelle um. Bitte die Adresse genau so eintragen, wie sie im Browser steht.")
        raise BlogError(f"Blog meldet Status {r.status_code}. {html.unescape(msg)}".strip())

    def news(self, method: str, path: str = "", data=None, params=None):
        """Newsletter über das Begleit-Plugin 'MCP-Hub für MailPoet'."""
        return self.call(method, "/newsletters" + path, data, params, root=NEWSLETTER)[0]

    def get(self, path, **params):
        return self.call("GET", path, params=params or None)[0]

    def me(self) -> dict:
        return self.get("/users/me", context="edit")

    def terms(self, taxonomy: str) -> list:
        out, page = [], 1
        while True:
            rows, hdr = self.call("GET", f"/{taxonomy}", params={"per_page": 100, "page": page, "hide_empty": "false"})
            out += rows
            if page >= int(hdr.get("X-WP-TotalPages") or 1):
                return out
            page += 1

    def term_ids(self, taxonomy: str, names) -> list:
        """Namen vorhandener Kategorien oder Schlagwörter -> Nummern. Neue werden bewusst nicht angelegt."""
        if not names:
            return []
        all_ = self.terms(taxonomy)
        by = {html.unescape(t["name"]).strip().lower(): t["id"] for t in all_}
        by.update({t["slug"].lower(): t["id"] for t in all_})
        ids, missing = [], []
        known = {t["id"] for t in all_}
        for n in names:
            key = str(n).strip().lower()
            if isinstance(n, int) or key.isdigit():
                if int(key) in known:
                    ids.append(int(key))
                else:
                    missing.append(str(n))
            elif key in by:
                ids.append(by[key])
            else:
                missing.append(str(n))
        if missing:
            what = "Kategorien" if taxonomy == "categories" else "Schlagwörter"
            raise BlogError(f"{what} gibt es nicht: {', '.join(missing)}. Vorhanden: "
                            + ", ".join(sorted(html.unescape(t['name']) for t in all_))
                            + ". Neue legt der Blog-Admin in WordPress an.")
        return ids

    def term_names(self, taxonomy: str, ids) -> list:
        if not ids:
            return []
        rows = self.get(f"/{taxonomy}", include=",".join(map(str, ids)), per_page=100)
        return [html.unescape(t["name"]) for t in rows]

    def upload(self, filename: str, mime: str, data: bytes) -> dict:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", filename).strip("-") or "bild"
        return self.call("POST", "/media", raw=data, headers={"Content-Type": mime,
                         "Content-Disposition": f'attachment; filename="{safe}"'})[0]


def text_of(rendered: str) -> str:
    """Gerendertes HTML grob als lesbarer Text."""
    t = re.sub(r"<!--.*?-->", "", rendered or "", flags=re.S)
    t = re.sub(r"<(br|/p|/h\d|/li|/blockquote|/pre)[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"<li[^>]*>", "- ", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(t)).strip()


# ---------- Markdown -> Gutenberg-Blöcke (das Übliche: Absätze, Überschriften, Listen, Zitate, Code, Bilder) ----------

def _inline(s: str) -> str:
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    s = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", lambda m: f'<a href="{html.escape(m[2])}">{m[1]}</a>', s)
    return s


def markdown_to_blocks(md: str) -> str:
    lines = (md or "").replace("\r\n", "\n").split("\n")
    out, i = [], 0
    def para(buf):
        if buf:
            out.append(f"<!-- wp:paragraph -->\n<p>{_inline(' '.join(x.strip() for x in buf))}</p>\n<!-- /wp:paragraph -->")
    buf = []
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            para(buf); buf = []
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i]); i += 1
            out.append('<!-- wp:code -->\n<pre class="wp-block-code"><code>' + html.escape("\n".join(code)) + "</code></pre>\n<!-- /wp:code -->")
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        img = re.match(r"^!\[([^\]]*)\]\((\S+?)\)\s*$", ln.strip())
        if m:
            para(buf); buf = []
            lvl = min(max(len(m[1]), 2), 6)          # H1 ist der Titel des Beitrags
            out.append(f'<!-- wp:heading {{"level":{lvl}}} -->\n<h{lvl} class="wp-block-heading">{_inline(m[2].strip())}</h{lvl}>\n<!-- /wp:heading -->'
                       if lvl != 2 else f'<!-- wp:heading -->\n<h2 class="wp-block-heading">{_inline(m[2].strip())}</h2>\n<!-- /wp:heading -->')
        elif img:
            para(buf); buf = []
            out.append(f'<!-- wp:image -->\n<figure class="wp-block-image"><img src="{html.escape(img[2])}" alt="{html.escape(img[1])}"/></figure>\n<!-- /wp:image -->')
        elif re.match(r"^\s*([-*+]|\d+[.)])\s+", ln):
            para(buf); buf = []
            ordered = bool(re.match(r"^\s*\d+[.)]", ln))
            items = []
            while i < len(lines) and re.match(r"^\s*([-*+]|\d+[.)])\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", lines[i])); i += 1
            tag = "ol" if ordered else "ul"
            attrs = ' {"ordered":true}' if ordered else ""
            body = "".join(f"<!-- wp:list-item -->\n<li>{_inline(x)}</li>\n<!-- /wp:list-item -->\n" for x in items)
            out.append(f'<!-- wp:list{attrs} -->\n<{tag} class="wp-block-list">{body}</{tag}>\n<!-- /wp:list -->')
            continue
        elif ln.startswith(">"):
            para(buf); buf = []
            q = []
            while i < len(lines) and lines[i].startswith(">"):
                q.append(lines[i].lstrip(">").strip()); i += 1
            out.append('<!-- wp:quote -->\n<blockquote class="wp-block-quote"><!-- wp:paragraph -->\n<p>'
                       + _inline(" ".join(q)) + "</p>\n<!-- /wp:paragraph --></blockquote>\n<!-- /wp:quote -->")
            continue
        elif not ln.strip():
            para(buf); buf = []
        else:
            buf.append(ln)
        i += 1
    para(buf)
    return "\n\n".join(out)
