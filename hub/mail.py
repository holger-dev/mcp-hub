"""IMAP/SMTP-Anbindung (nur Standardbibliothek)."""
import base64
import datetime as dt
import email
import email.policy
import imaplib
import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, formatdate, make_msgid, parseaddr
from zoneinfo import ZoneInfo

from . import config
from html.parser import HTMLParser

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
SPECIAL = {
    "drafts": ("\\Drafts", ["Drafts", "Entwürfe", "INBOX.Drafts", "INBOX.Entwürfe", "Draft"]),
    "sent": ("\\Sent", ["Sent", "Gesendet", "Sent Items", "Sent Messages", "Gesendete Objekte",
                        "Gesendete Elemente", "INBOX.Sent", "INBOX.Gesendet"]),
    "trash": ("\\Trash", ["Trash", "Papierkorb", "Deleted Items", "Deleted Messages", "Gelöschte Elemente",
                          "Gelöschte Objekte", "INBOX.Trash", "INBOX.Papierkorb"]),
    "archive": ("\\Archive", ["Archive", "Archiv", "INBOX.Archive", "INBOX.Archiv"]),
    "junk": ("\\Junk", ["Junk", "Spam", "INBOX.Junk", "INBOX.Spam"]),
}


class MailError(Exception):
    pass


def mutf7_encode(s: str) -> str:
    out, buf = [], ""

    def flush():
        nonlocal buf
        if buf:
            b = base64.b64encode(buf.encode("utf-16-be")).decode().rstrip("=").replace("/", ",")
            out.append("&" + b + "-")
            buf = ""

    for ch in s:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf += ch
    flush()
    return "".join(out)


def mutf7_decode(s: str) -> str:
    def rep(m):
        b = m.group(1)
        if b == "":
            return "&"
        b = b.replace(",", "/")
        b += "=" * (-len(b) % 4)
        try:
            return base64.b64decode(b).decode("utf-16-be")
        except Exception:
            return m.group(0)

    return re.sub(r"&([^-]*)-", rep, s)


def qname(name: str) -> str:
    return '"' + mutf7_encode(name).replace("\\", "\\\\").replace('"', '\\"') + '"'


def qstr(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def imap_date(iso: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    if not m:
        raise MailError(f"Datum bitte als JJJJ-MM-TT angeben, nicht '{iso}'.")
    return f"{int(m[3])}-{MONTHS[int(m[2]) - 1]}-{m[1]}"


def uid_set(uids) -> str:
    ids = sorted({int(u) for u in uids})
    if not ids:
        raise MailError("Keine Nachrichten (UIDs) angegeben.")
    return ",".join(str(i) for i in ids)


def expand_set(s: str) -> list:
    out = []
    for part in s.split(","):
        if ":" in part:
            a, b = part.split(":")
            out.extend(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return out


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    try:
        p.feed(html)
    except Exception:
        return html
    text = "".join(p.out)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def parse_fetch(data) -> list:
    """Zerlegt eine FETCH-Antwort von imaplib in (Metadaten, Inhalt)-Paare."""
    out, i = [], 0
    while i < len(data):
        item = data[i]
        if isinstance(item, tuple):
            meta, body = item[0], item[1]
            if i + 1 < len(data) and isinstance(data[i + 1], bytes):
                meta += b" " + data[i + 1]
                i += 1
            out.append((meta.decode("ascii", "replace"), body))
        i += 1
    return out


def meta_fields(meta: str) -> dict:
    uid = re.search(r"UID (\d+)", meta)
    flags = re.search(r"FLAGS \(([^)]*)\)", meta)
    size = re.search(r"RFC822\.SIZE (\d+)", meta)
    return {
        "uid": int(uid[1]) if uid else None,
        "flags": flags[1].split() if flags else [],
        "size": int(size[1]) if size else None,
    }


class Imap:
    def __init__(self, cfg: dict, password: str):
        self.cfg, self.password, self.c, self.caps = cfg, password, None, []

    def __enter__(self):
        cfg = self.cfg
        ctx = ssl.create_default_context()
        host, port = cfg["imap_host"], int(cfg.get("imap_port") or 993)
        try:
            if cfg.get("imap_security", "ssl") == "ssl":
                self.c = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=30)
            elif cfg.get("imap_security") == "none" and os.environ.get("HUB_TEST_PLAINTEXT") == "1":
                self.c = imaplib.IMAP4(host, port, timeout=30)  # nur für die automatischen Tests
            else:
                self.c = imaplib.IMAP4(host, port, timeout=30)
                self.c.starttls(ctx)
            self.c.login(cfg["username"], self.password)
            typ, dat = self.c.capability()
            self.caps = dat[-1].decode("ascii", "replace").upper().split() if dat and dat[-1] else []
        except imaplib.IMAP4.error as e:
            raise MailError(f"IMAP-Anmeldung an {host} fehlgeschlagen: {e}") from None
        except OSError as e:
            raise MailError(f"IMAP-Server {host}:{port} nicht erreichbar: {e}") from None
        return self

    def __exit__(self, *exc):
        try:
            self.c.logout()
        except Exception:
            pass

    def _ok(self, res, what: str):
        typ, dat = res
        if typ != "OK":
            detail = dat[0].decode("utf-8", "replace") if dat and isinstance(dat[0], bytes) else ""
            raise MailError(f"{what} fehlgeschlagen: {detail}")
        return dat

    # --- Ordner ---

    def folders(self) -> list:
        dat = self._ok(self.c.list(), "Ordnerliste")
        out = []
        for line in dat:
            if line is None:
                continue
            if isinstance(line, tuple):
                head, name = line[0], line[1]
            else:
                head, name = line, None
            m = re.match(rb'\((?P<f>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) ?(?P<n>.*)', head)
            if not m:
                continue
            if name is None:
                name = m["n"].strip()
                if name.startswith(b'"') and name.endswith(b'"'):
                    name = name[1:-1].replace(b'\\"', b'"').replace(b"\\\\", b"\\")
            flags = m["f"].decode("ascii", "replace").split()
            if "\\Noselect" in flags:
                continue
            out.append({"name": mutf7_decode(name.decode("utf-8", "replace")), "flags": flags})
        return out

    def special(self, kind: str) -> str:
        override = self.cfg.get(kind + "_folder")
        if override:
            return override
        flag, names = SPECIAL[kind]
        folders = self.folders()
        for f in folders:
            if flag in f["flags"]:
                return f["name"]
        lower = {f["name"].lower(): f["name"] for f in folders}
        for n in names:
            for cand in (n.lower(), "inbox." + n.lower(), "inbox/" + n.lower()):
                if cand in lower:
                    return lower[cand]
        raise MailError(f"Ordner für '{kind}' nicht gefunden. Bitte in der Weboberfläche beim Dienst eintragen.")

    def select(self, folder: str, readonly: bool = True):
        typ, dat = self.c.select(qname(folder), readonly=readonly)
        if typ != "OK":
            raise MailError(f"Ordner '{folder}' nicht gefunden.")
        return int(dat[0]) if dat and dat[0] else 0

    def create_folder(self, name: str):
        self._ok(self.c.create(qname(name)), f"Ordner '{name}' anlegen")
        try:
            self.c.subscribe(qname(name))
        except Exception:
            pass

    # --- Suchen und Lesen ---

    def _search(self, *crit) -> set:
        dat = self._ok(self.c.uid("SEARCH", *crit), "Suche")
        return {int(u) for u in (dat[0] or b"").split()}

    def search(self, folder="INBOX", sender=None, recipient=None, subject=None, text=None, since=None,
               before=None, unseen=None, flagged=None, limit=30, uids_only=False) -> dict:
        total = self.select(folder, True)
        crit, literals = [], []
        for key, val in (("FROM", sender), ("TO", recipient), ("SUBJECT", subject), ("TEXT", text)):
            if val:
                if val.isascii():
                    crit += [key, qstr(val)]
                else:
                    literals.append((key, val))
        if since:
            crit += ["SINCE", imap_date(since)]
        if before:
            crit += ["BEFORE", imap_date(before)]
        if unseen is not None:
            crit.append("UNSEEN" if unseen else "SEEN")
        if flagged is not None:
            crit.append("FLAGGED" if flagged else "UNFLAGGED")
        uids = None
        if crit or not literals:
            uids = self._search(*(crit or ["ALL"]))
        for key, val in literals:  # Umlaute: je Begriff eine eigene Suche mit UTF-8-Literal
            self.c.literal = val.encode("utf-8")
            found = self._search("CHARSET", "UTF-8", key)
            uids = found if uids is None else uids & found
        ordered = sorted(uids, reverse=True)
        if uids_only:
            return {"folder": folder, "in_folder": total, "matches": len(ordered), "uids": ordered[:5000]}
        return {"folder": folder, "in_folder": total, "matches": len(ordered),
                "messages": self.summaries(ordered[:limit])}

    def senders(self, folder="INBOX", since=None, before=None, top=40) -> dict:
        """Zählt die Mails eines Ordners je Absender, ohne die Mails einzeln durch den Chat zu schicken."""
        total = self.select(folder, True)
        crit = []
        if since:
            crit += ["SINCE", imap_date(since)]
        if before:
            crit += ["BEFORE", imap_date(before)]
        uids = sorted(self._search(*(crit or ["ALL"])))
        counts, names = {}, {}
        for i in range(0, len(uids), 400):
            dat = self._ok(self.c.uid("FETCH", uid_set(uids[i:i + 400]), "(UID BODY.PEEK[HEADER.FIELDS (FROM)])"), "Abruf")
            for meta, body in parse_fetch(dat):
                msg = email.message_from_bytes(body, policy=email.policy.default)
                name, addr = parseaddr(str(msg.get("From", "") or ""))
                addr = addr.lower() or "(unbekannt)"
                counts[addr] = counts.get(addr, 0) + 1
                names.setdefault(addr, name)
        ranked = sorted(counts.items(), key=lambda kv: -kv[1])
        return {"folder": folder, "in_folder": total, "gezaehlt": len(uids), "absender_gesamt": len(ranked),
                "top": [{"adresse": a, "name": names[a], "anzahl": n} for a, n in ranked[:top]]}

    def summaries(self, uids) -> list:
        if not uids:
            return []
        dat = self._ok(self.c.uid(
            "FETCH", uid_set(uids),
            "(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID)])"), "Abruf")
        out = []
        for meta, body in parse_fetch(dat):
            f = meta_fields(meta)
            msg = email.message_from_bytes(body, policy=email.policy.default)
            f.update({k: str(msg.get(h, "") or "") for k, h in
                      (("from", "From"), ("to", "To"), ("cc", "Cc"), ("subject", "Subject"), ("date", "Date"))})
            out.append(f)
        out.sort(key=lambda m: m["uid"] or 0, reverse=True)
        return out

    def raw(self, folder: str, uid: int) -> tuple:
        self.select(folder, True)
        dat = self._ok(self.c.uid("FETCH", str(int(uid)), "(UID FLAGS BODY.PEEK[])"), "Abruf")
        parts = parse_fetch(dat)
        if not parts:
            raise MailError(f"Nachricht {uid} in '{folder}' nicht gefunden.")
        return parts[0]

    def read(self, folder: str, uid: int, max_chars: int = 20000) -> dict:
        meta, body = self.raw(folder, uid)
        msg = email.message_from_bytes(body, policy=email.policy.default)
        part = msg.get_body(preferencelist=("plain", "html"))
        text = ""
        if part is not None:
            try:
                text = part.get_content()
            except Exception:
                text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
            if part.get_content_type() == "text/html":
                text = html_to_text(text)
        atts = [{"index": i, "name": p.get_filename() or "(ohne Namen)", "type": p.get_content_type(),
                 "bytes": len(p.get_payload(decode=True) or b"")} for i, p in enumerate(msg.iter_attachments())]
        out = meta_fields(meta)
        out.update({h.lower().replace("-", "_"): str(msg.get(h, "") or "") for h in
                    ("From", "To", "Cc", "Reply-To", "Subject", "Date", "Message-ID", "References")})
        out.update({"folder": folder, "uid": int(uid), "attachments": atts,
                    "truncated": len(text) > max_chars, "text": text[:max_chars]})
        return out

    def attachments(self, folder: str, uid: int) -> list:
        """Alle Anhänge einer Mail als (Dateiname, Typ, Inhalt)."""
        _, body = self.raw(folder, uid)
        msg = email.message_from_bytes(body, policy=email.policy.default)
        return [(p.get_filename() or f"anhang-{i}", p.get_content_type(), p.get_payload(decode=True) or b"")
                for i, p in enumerate(msg.iter_attachments())]

    # --- Ändern ---

    def move(self, folder: str, uids, target: str) -> list:
        """Verschiebt Nachrichten. Gibt die neuen UIDs im Zielordner zurück, sofern der Server sie meldet."""
        if folder == target:
            raise MailError("Quell- und Zielordner sind gleich.")
        self.select(folder, False)
        s = uid_set(uids)
        self.c.response("COPYUID")  # alte Einträge verwerfen
        if "MOVE" in self.caps:
            self._ok(self.c.uid("MOVE", s, qname(target)), "Verschieben")
        else:
            self._ok(self.c.uid("COPY", s, qname(target)), "Kopieren")
            self._ok(self.c.uid("STORE", s, "+FLAGS.SILENT", "(\\Deleted)"), "Markieren")
            if "UIDPLUS" in self.caps:
                self._ok(self.c.uid("EXPUNGE", s), "Entfernen")
            else:
                self._ok(self.c.expunge(), "Entfernen")
        typ, resp = self.c.response("COPYUID")
        if resp and resp[0]:
            parts = resp[0].decode("ascii", "replace").split()
            if len(parts) >= 3:
                return expand_set(parts[2])
        return []

    def flag(self, folder: str, uids, seen=None, flagged=None):
        self.select(folder, False)
        s = uid_set(uids)
        for val, name in ((seen, "\\Seen"), (flagged, "\\Flagged")):
            if val is not None:
                self._ok(self.c.uid("STORE", s, ("+" if val else "-") + "FLAGS.SILENT", f"({name})"), "Markieren")

    def append(self, folder: str, raw: bytes, flags: str = ""):
        self._ok(self.c.append(qname(folder), flags, imaplib.Time2Internaldate(time.time()), raw),
                 f"Ablegen in '{folder}'")

    def test(self) -> str:
        return f"IMAP ok ({len(self.folders())} Ordner)"


MAX_ATTACH = 20 * 1024 * 1024


def extract_text(name: str, ctype: str, data: bytes):
    """Liest den Text aus einem Anhang. Gibt None zurück, wenn das Format nicht unterstützt wird."""
    low = (name or "").lower()
    if ctype == "application/pdf" or low.endswith(".pdf"):
        import io
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                return "[PDF ist passwortgeschützt und kann nicht gelesen werden.]"
            pages = [(pg.extract_text() or "").strip() for pg in reader.pages[:80]]
        except Exception as e:
            return f"[PDF konnte nicht gelesen werden: {type(e).__name__}]"
        text = "\n\n".join(f"--- Seite {i + 1} ---\n{t}" for i, t in enumerate(pages) if t)
        more = f"\n\n[{len(reader.pages) - 80} weitere Seiten nicht gelesen]" if len(reader.pages) > 80 else ""
        return (text + more) if text else ("[Das PDF enthält keinen Text, vermutlich ein Scan. "
                                           f"{len(reader.pages)} Seite(n).]")
    if low.endswith(".docx"):
        import io
        import zipfile
        try:
            xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8", "replace")
        except Exception:
            return "[Word-Datei konnte nicht gelesen werden.]"
        xml = re.sub(r"</w:p>", "\n", xml)
        return html_to_text(re.sub(r"<[^>]+>", "", xml)) if False else re.sub(r"<[^>]+>", "", xml).strip()
    if ctype.startswith("text/") or low.endswith((".txt", ".csv", ".md", ".ics", ".vcf", ".json", ".xml", ".log")):
        text = data.decode("utf-8", "replace")
        return html_to_text(text) if ctype == "text/html" or low.endswith((".html", ".htm")) else text
    return None


def build_message(cfg: dict, to, cc=None, bcc=None, subject="", body="", reply=None, attachments=None) -> EmailMessage:
    """reply: dict mit message_id, references, quote (optional) der Ursprungsnachricht.
    attachments: Liste aus (Dateiname, Typ, Inhalt)."""
    def addrs(v):
        if not v:
            return []
        return [a.strip() for a in (v if isinstance(v, list) else re.split(r"[;,]", v)) if a.strip()]

    sender = cfg.get("from_address") or cfg["username"]
    msg = EmailMessage(policy=email.policy.SMTP)
    msg["From"] = formataddr((cfg.get("from_name") or "", sender))
    if not addrs(to):
        raise MailError("Kein Empfänger angegeben.")
    msg["To"] = ", ".join(addrs(to))
    if addrs(cc):
        msg["Cc"] = ", ".join(addrs(cc))
    if addrs(bcc):
        msg["Bcc"] = ", ".join(addrs(bcc))
    msg["Subject"] = subject or ""
    try:
        msg["Date"] = format_datetime(dt.datetime.now(ZoneInfo(config.DEFAULT_TZ)))
    except Exception:
        msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    if reply:
        if reply.get("message_id"):
            msg["In-Reply-To"] = reply["message_id"]
            msg["References"] = ((reply.get("references") or "") + " " + reply["message_id"]).strip()
        if reply.get("quote"):
            quoted = "\n".join("> " + line for line in reply["quote"].splitlines())
            body = f"{body}\n\n{reply.get('intro', '')}\n{quoted}"
    msg.set_content(body or "")
    total = 0
    for name, ctype, data in attachments or []:
        total += len(data)
        if total > MAX_ATTACH:
            raise MailError("Die Anhänge sind zusammen größer als 20 MB.")
        main, _, sub = (ctype or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=main or "application", subtype=sub or "octet-stream", filename=name)
    return msg


def smtp_connect(cfg: dict, password: str):
    host, port = cfg["smtp_host"], int(cfg.get("smtp_port") or 587)
    ctx = ssl.create_default_context()
    try:
        if cfg.get("smtp_security", "starttls") == "ssl":
            s = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30)
        else:
            s = smtplib.SMTP(host, port, timeout=30)
            s.starttls(context=ctx)
        s.login(cfg.get("smtp_username") or cfg["username"], password)
        return s
    except smtplib.SMTPException as e:
        raise MailError(f"SMTP-Anmeldung an {host} fehlgeschlagen: {e}") from None
    except OSError as e:
        raise MailError(f"SMTP-Server {host}:{port} nicht erreichbar: {e}") from None


def send(cfg: dict, password: str, msg: EmailMessage):
    s = smtp_connect(cfg, password)
    try:
        s.send_message(msg)
    except smtplib.SMTPException as e:
        raise MailError(f"Senden fehlgeschlagen: {e}") from None
    finally:
        try:
            s.quit()
        except Exception:
            pass


def test(cfg: dict, password: str) -> str:
    with Imap(cfg, password) as m:
        res = m.test()
    if cfg.get("smtp_host"):
        smtp_connect(cfg, password).quit()
        res += ", SMTP ok"
    return res
