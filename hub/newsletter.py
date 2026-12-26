"""MailPoet-Newsletter: Markdown -> Inhalt des klassischen MailPoet-Editors, Gestaltung aus einem vorhandenen Newsletter."""
import copy
import html
import re

from .blog import BlogError, text_of

HEAD = {"header", "image", "spacer", "divider", "social"}
FOOT = {"footer", "spacer", "divider", "social"}
GAP = '<p style="font-size: 6px; line-height: 6px;">&nbsp;</p>'

DEFAULT_STYLES = {
    "text": {"fontColor": "#000000", "fontFamily": "Arial", "fontSize": "14px", "lineHeight": "1.6"},
    "h1": {"fontColor": "#111111", "fontFamily": "Arial", "fontSize": "28px", "lineHeight": "1.6"},
    "h2": {"fontColor": "#222222", "fontFamily": "Arial", "fontSize": "22px", "lineHeight": "1.6"},
    "h3": {"fontColor": "#222222", "fontFamily": "Arial", "fontSize": "18px", "lineHeight": "1.6"},
    "link": {"fontColor": "#0b6e99", "textDecoration": "underline"},
    "wrapper": {"backgroundColor": "#ffffff"}, "body": {"backgroundColor": "#f3f3f3"}}

_BUTTON = re.compile(r"^\[(?:Button|Knopf):\s*([^\]]+)\]\((https?://[^)\s]+)\)$", re.I)
_IMAGE = re.compile(r"^!\[([^\]]*)\]\((https?://\S+?)\)$")
_LIST = re.compile(r"^\s*([-*+]|\d+[.)])\s+")


def _box(orientation: str, blocks: list) -> dict:
    return {"type": "container", "orientation": orientation, "columnLayout": False, "image": {"src": None, "display": "scale"},
            "styles": {"block": {"backgroundColor": "transparent"}}, "blocks": blocks}


def _row(leaves: list) -> dict:
    return _box("horizontal", [_box("vertical", leaves)])


def _spacer(px: int = 20) -> dict:
    return {"type": "spacer", "styles": {"block": {"backgroundColor": "transparent", "height": f"{px}px"}}}


def _footer() -> dict:
    return {"type": "footer",
            "text": '<p><a href="[link:subscription_unsubscribe_url]">Abmelden</a> · '
                    '<a href="[link:subscription_manage_url]">Abo verwalten</a></p>',
            "styles": {"block": {"backgroundColor": "transparent"},
                       "text": {"fontColor": "#666666", "fontFamily": "Arial", "fontSize": "11px", "textAlign": "center"},
                       "link": {"fontColor": "#666666", "textDecoration": "underline"}}}


def leaves(node: dict) -> list:
    if node.get("type") == "container":
        return [x for b in node.get("blocks") or [] for x in leaves(b)]
    return [node]


def _types(node: dict) -> set:
    return {x.get("type") for x in leaves(node)}


def _inline(s: str) -> str:
    keep = []                                   # Code und Links zuerst beiseite, damit * und _ darin nichts auslösen

    def put(x):
        keep.append(x)
        return f"\x00{len(keep) - 1}\x00"

    def fmt(t):
        t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
        t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)
        return re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<em>\1</em>", t)
    s = html.escape(s.replace("\x00", ""), quote=False)
    s = re.sub(r"`([^`]+)`", lambda m: put(f'<span style="font-family: Courier New, monospace;">{m[1]}</span>'), s)
    s = re.sub(r"\[([^\]]+)\]\(((?:https?://|mailto:)[^)\s]+)\)",
               lambda m: put('<a href="' + m[2].replace('"', "%22") + '">') + m[1] + put("</a>"), s)
    s = fmt(s)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m[1])], s)


def markdown_to_leaves(md: str, accent: str = "#0b6e99", button: dict | None = None) -> list:
    """Absätze, Überschriften, Listen, Zitate und Kästen (```) werden Textblöcke; Bilder, --- und
    [Button: Text](https://…) auf eigener Zeile werden eigene Blöcke."""
    out, text, para = [], [], []
    lines = (md or "").replace("\r\n", "\n").split("\n")

    def end_para():
        if para:
            text.append(f"<p>{_inline(' '.join(x.strip() for x in para))}</p>")
            para.clear()

    def end_text():
        end_para()
        if text:
            out.append({"type": "text", "text": f"\n{GAP}\n".join(text)})
            text.clear()

    i = 0
    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```"):
            end_para()
            i += 1
            code = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(html.escape(lines[i], quote=False))
                i += 1
            text.append('<p style="font-family: Courier New, monospace; background-color: #eef7f8; padding: 12px; '
                        f'border-left: 3px solid {accent};">' + "<br>".join(code) + "</p>")
        elif m := _BUTTON.match(s):
            end_text()
            out.append({"type": "button", "text": m[1].strip(), "url": m[2], "styles": {"block": copy.deepcopy(button) if button else {
                "backgroundColor": accent, "borderColor": accent, "borderWidth": "1px", "borderRadius": "5px", "borderStyle": "solid",
                "width": "240px", "lineHeight": "40px", "fontColor": "#ffffff", "fontFamily": "Arial", "fontSize": "16px",
                "fontWeight": "normal", "textAlign": "center"}}})
        elif m := _IMAGE.match(s):
            end_text()
            out.append({"type": "image", "link": "", "src": m[2], "alt": m[1], "fullWidth": False, "width": "620px", "height": "auto",
                        "styles": {"block": {"textAlign": "center"}}})
        elif re.fullmatch(r"-{3,}|\*{3,}", s):
            end_text()
            out.append({"type": "divider", "styles": {"block": {"backgroundColor": "transparent", "padding": "12px",
                                                                "borderStyle": "solid", "borderWidth": "1px", "borderColor": "#cccccc"}}})
        elif m := re.match(r"^(#{1,6})\s+(.*)$", ln):
            end_para()
            n = min(len(m[1]), 3)
            text.append(f"<h{n}>{_inline(m[2].strip())}</h{n}>")
        elif _LIST.match(ln):
            end_para()
            tag = "ol" if re.match(r"^\s*\d", ln) else "ul"
            items = []
            while i < len(lines) and _LIST.match(lines[i]):
                items.append(f"<li>{_inline(_LIST.sub('', lines[i]).strip())}</li>")
                i += 1
            text.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        elif ln.startswith(">"):
            end_para()
            q = []
            while i < len(lines) and lines[i].startswith(">"):
                q.append(lines[i].lstrip(">").strip())
                i += 1
            text.append(f"<blockquote><p>{_inline(' '.join(q))}</p></blockquote>")
            continue
        elif not s:
            end_para()
        else:
            para.append(ln)
        i += 1
    end_text()
    return out


def _head_len(items: list) -> int:
    """Länge des Kopfs: Logo, Trenner und Abstände; ein kurzer Text zählt nur mit, wenn ihm ein Trenner folgt."""
    for i, b in enumerate(items):
        if b.get("type") == "divider" and all(
                x.get("type") in HEAD or (x.get("type") == "text" and len(text_of(x.get("text"))) <= 80) for x in items[:i]):
            return i + 1
        if b.get("type") not in HEAD | {"text"}:
            break
    n = 0
    while n < len(items) and items[n].get("type") in HEAD:
        n += 1
    return n


def build(md: str, base: dict | None = None) -> dict:
    """Neuer Inhalt; Farben, Schriften, Kopf und Fuß kommen aus base (Inhalt eines vorhandenen Newsletters)."""
    base = copy.deepcopy(base) if base and (base.get("content") or {}).get("blocks") else None
    styles = (base or {}).get("globalStyles") or copy.deepcopy(DEFAULT_STYLES)
    accent = str((styles.get("link") or {}).get("fontColor") or "")
    if not re.fullmatch(r"#[0-9a-fA-F]{3,6}", accent):
        accent = "#0b6e99"
    rows = base["content"]["blocks"] if base else []
    button = next((x["styles"]["block"] for r in rows for x in leaves(r)
                   if x.get("type") == "button" and (x.get("styles") or {}).get("block")), None)
    new = markdown_to_leaves(md, accent, button)
    if not new:
        raise BlogError("Der Newsletter hat keinen Inhalt.")
    if not base:
        return {"content": _box("vertical", [_row([_spacer()] + new), _row([_spacer(), _footer()])]), "globalStyles": styles}
    a, z = 0, len(rows)
    while z > a and _types(rows[z - 1]) <= FOOT:
        z -= 1
    while a < z and _types(rows[a]) <= HEAD:
        a += 1
    middle = rows[a:z]
    row = _row(new)
    if middle:
        first, last = middle[0], middle[-1]
        single = lambda r: r.get("type") == "container" and len(r.get("blocks") or []) == 1 and r["blocks"][0].get("type") == "container"
        if single(first):
            row = copy.deepcopy(first)
            items = first["blocks"][0].get("blocks") or []
            row["blocks"][0]["blocks"] = items[:_head_len(items)] + new
        if single(last) and "footer" in _types(last):        # Fuß steckt in derselben Zeile wie der Text
            items = last["blocks"][0].get("blocks") or []
            n = len(items)
            while n and items[n - 1].get("type") in FOOT:
                n -= 1
            row["blocks"][0]["blocks"] += items[n:]
    base["content"]["blocks"] = rows[:a] + [row] + rows[z:]
    if not any("[link:subscription_unsubscribe" in str(x.get("text")) for r in base["content"]["blocks"] for x in leaves(r)):
        base["content"]["blocks"].append(_row([_spacer(), _footer()]))
    return base


def plain(n: dict) -> str:
    """Lesbarer Text eines Newsletters, Links mit Adresse."""
    def txt(s):
        s = re.sub(r'<a\b[^>]*?href="([^"]*)"[^>]*>(.*?)</a>', r"\2 (\1)", s or "", flags=re.S | re.I)
        return text_of(s)
    if n.get("post_content"):
        return txt(n["post_content"])
    out = []
    for b in leaves((n.get("body") or {}).get("content") or {}):
        t = b.get("type")
        if t in ("text", "header", "footer"):
            out.append(re.sub(r"\n\s*\n+", "\n\n", txt(b.get("text")).replace("\xa0", "")).strip())
        elif t == "button":
            out.append(f"[Knopf: {b.get('text')}] ({b.get('url')})")
        elif t == "image":
            out.append(f"[Bild: {b.get('alt') or 'ohne Beschreibung'}] ({b.get('src')})")
        elif t == "divider":
            out.append("---")
    return "\n\n".join(x for x in out if x)
