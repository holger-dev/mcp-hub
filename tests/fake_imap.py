"""Winziger IMAP-Server im Speicher, nur für Tests (kein TLS)."""
import re
import socketserver
import threading

BOXES = {}      # Name (mUTF-7) -> {"flags": "...", "next": int, "msgs": {uid: [flags:set, bytes]}}
LOG = []


def box(name, flags=""):
    BOXES[name] = {"flags": flags, "next": 1, "msgs": {}}


def add(name, raw, flags=()):
    b = BOXES[name]
    uid = b["next"]
    b["next"] += 1
    b["msgs"][uid] = [set(flags), raw]
    return uid


def uids(spec, b):
    out = []
    for part in spec.split(","):
        if ":" in part:
            a, z = part.split(":")
            out += [u for u in sorted(b["msgs"]) if int(a) <= u <= (10**9 if z == "*" else int(z))]
        elif int(part) in b["msgs"]:
            out.append(int(part))
    return out


def unq(s):
    s = s.strip()
    return s[1:-1].replace('\\"', '"').replace("\\\\", "\\") if s.startswith('"') else s


class H(socketserver.StreamRequestHandler):
    def w(self, text):
        self.wfile.write(text.encode() + b"\r\n")

    def readcmd(self):
        line = self.rfile.readline()
        if not line:
            return None, []
        lits = []
        while True:
            m = re.search(rb"\{(\d+)\}\r\n$", line)
            if not m:
                break
            self.w("+ go")
            lits.append(self.rfile.read(int(m[1])))
            line = line[:m.start()] + b"\x00LIT\x00" + self.rfile.readline()
        return line.decode("utf-8", "replace").rstrip("\r\n"), lits

    def handle(self):
        self.w("* OK fake ready")
        sel = None
        while True:
            line, lits = self.readcmd()
            if line is None:
                return
            LOG.append(line)
            tag, _, rest = line.partition(" ")
            cmd, _, args = rest.partition(" ")
            cmd = cmd.upper()
            if cmd == "UID":
                cmd2, _, args = args.partition(" ")
                cmd = "UID " + cmd2.upper()
            if cmd == "CAPABILITY":
                self.w("* CAPABILITY IMAP4rev1 MOVE UIDPLUS SPECIAL-USE")
            elif cmd == "LOGIN":
                u, p = [unq(x) for x in re.findall(r'"(?:[^"\\]|\\.)*"|\S+', args)][:2]
                if (u, p) != ("mia", "pass wort"):
                    self.w(f"{tag} NO [AUTHENTICATIONFAILED] falsch")
                    continue
            elif cmd == "LIST":
                for n, b in BOXES.items():
                    self.w(f'* LIST ({b["flags"]}) "/" "{n}"')
            elif cmd in ("SELECT", "EXAMINE"):
                name = unq(args)
                if name not in BOXES:
                    self.w(f"{tag} NO gibt es nicht")
                    continue
                sel = BOXES[name]
                self.w(f"* {len(sel['msgs'])} EXISTS")
            elif cmd in ("CREATE", "SUBSCRIBE"):
                if cmd == "CREATE":
                    box(unq(args))
            elif cmd == "UID SEARCH":
                terms = args.replace("\x00LIT\x00", "").split()
                hit = set(sel["msgs"])
                def text(u):
                    import email, email.policy
                    m = email.message_from_bytes(sel["msgs"][u][1], policy=email.policy.default)
                    return (" ".join(str(v) for v in m.values()) + " " + m.get_body().get_content()).lower()
                toks = re.findall(r'"(?:[^"\\]|\\.)*"|\S+', args.replace("\x00LIT\x00", " \x01"))
                i, li = 0, 0
                while i < len(toks):
                    t = toks[i].upper()
                    if t in ("FROM", "TO", "SUBJECT", "TEXT"):
                        val = toks[i + 1]
                        if val == "\x01":
                            val = lits[li].decode("utf-8"); li += 1
                        hit = {u for u in hit if unq(val).lower() in text(u)}
                        i += 2
                    elif t == "CHARSET":
                        i += 2
                    elif t in ("UNSEEN", "SEEN"):
                        hit = {u for u in hit if ("\\Seen" in sel["msgs"][u][0]) == (t == "SEEN")}
                        i += 1
                    else:
                        i += 2 if t in ("SINCE", "BEFORE") else 1
                self.w("* SEARCH " + " ".join(str(u) for u in sorted(hit)))
            elif cmd == "UID FETCH":
                spec, _, what = args.partition(" ")
                for n, u in enumerate(uids(spec, sel), 1):
                    flags, raw = sel["msgs"][u]
                    data = raw if "BODY.PEEK[]" in what else raw.split(b"\r\n\r\n")[0] + b"\r\n\r\n"
                    self.wfile.write(f"* {n} FETCH (UID {u} RFC822.SIZE {len(raw)} BODY[] {{{len(data)}}}\r\n".encode() + data
                                     + f" FLAGS ({' '.join(sorted(flags))}))\r\n".encode())
            elif cmd == "UID MOVE":
                spec, _, target = args.partition(" ")
                dst, moved, new = BOXES[unq(target)], uids(spec, sel), []
                for u in moved:
                    new.append(add(unq(target), sel["msgs"][u][1], sel["msgs"][u][0]))
                    del sel["msgs"][u]
                if moved:
                    self.w(f"* OK [COPYUID 1 {','.join(map(str, moved))} {','.join(map(str, new))}] Moved")
            elif cmd == "UID STORE":
                spec, op, fl = args.split(" ", 2)
                for u in uids(spec, sel):
                    for f in re.findall(r"\\\w+", fl):
                        (sel["msgs"][u][0].add if op.startswith("+") else sel["msgs"][u][0].discard)(f)
            elif cmd == "APPEND":
                name = unq(re.match(r'("(?:[^"\\]|\\.)*"|\S+)', args)[1])
                fl = re.search(r"\(([^)]*)\)", args)
                add(name, lits[0], fl[1].split() if fl else ())
            elif cmd == "LOGOUT":
                self.w("* BYE")
                self.w(f"{tag} OK bye")
                return
            self.w(f"{tag} OK done")


def start(port=8767):
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
