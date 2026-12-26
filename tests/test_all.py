"""Prüft Parser, DAV-Werkzeuge (gegen Test-Server) und den kompletten Web/OAuth/MCP-Ablauf.
Aufruf:  python tests/test_all.py"""
import base64, hashlib, json, os, re, subprocess, sys, tempfile, time
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from cryptography.fernet import Fernet

tmp = tempfile.mkdtemp()
os.environ.update(HUB_MASTER_KEY=Fernet.generate_key().decode(), HUB_SESSION_SECRET="x" * 40, HUB_DATA_DIR=tmp,
                  HUB_BASE_URL="http://localhost:8765", HUB_ALLOWED_REDIRECTS="http://localhost:9999/cb")
import requests
import fake_dav
from hub import actions, crypto, dav, db, mail, tools

# Konto 1 ist das Testkonto; alle direkten Werkzeugaufrufe unten laufen in seinem Namen.
db.x("INSERT INTO users(id,username,is_admin,created) VALUES(1,'mia',1,?)", (time.time(),))
db.set_user(1)

# ---------- Parser ----------
assert mail.mutf7_encode("Entwürfe") == "Entw&APw-rfe" and mail.mutf7_decode("Entw&APw-rfe") == "Entwürfe"
assert mail.mutf7_decode(mail.mutf7_encode("Gelöschte & alte Dinge")) == "Gelöschte & alte Dinge"
assert mail.imap_date("2026-11-08") == "8-Nov-2026" and mail.expand_set("3:5,9") == [3, 4, 5, 9]
fetch = [(b'1 (UID 42 RFC822.SIZE 900 BODY[HEADER.FIELDS (FROM SUBJECT)] {60}',
          b'From: =?utf-8?q?J=C3=BCrgen?= <j@example.org>\r\nSubject: Hallo\r\n\r\n'), b' FLAGS (\\Seen \\Flagged))']
meta, body = mail.parse_fetch(fetch)[0]
f = mail.meta_fields(meta)
assert f["uid"] == 42 and "\\Flagged" in f["flags"] and f["size"] == 900, f
msg = mail.build_message({"username": "a@b.de", "from_name": "Mia"}, ["x@y.de"], subject="Prüfung", body="Grüße")
assert "x@y.de" in msg["To"] and msg["Message-ID"]
assert "Hallo Welt" in mail.html_to_text("<html><head><style>x</style></head><body><p>Hallo <b>Welt</b></p></body></html>")
ics = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Lange\\, Zeile mit Umbruch und noch mehr Text damit gefal\r\n tet wird\r\nDTSTART;TZID=Europe/Berlin:20261118T150000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
ev = dav.parse(ics)[0].find("VEVENT")[0]
assert dav.event_summary(ev)["summary"].startswith("Lange, Zeile") and "gefaltet" in dav.event_summary(ev)["summary"]
assert dav.event_summary(ev)["start"] == "2026-11-18T15:00 [Europe/Berlin]"
assert dav.event_summary(ev, "Europe/Berlin")["start"] == "2026-11-18T15:00"
assert dav.show_time("", "20261118T170000Z", "Europe/Berlin") == "2026-11-18T18:00"
assert dav.show_time("VALUE=DATE", "20261119", "Europe/Berlin", end_of_all_day=True) == "2026-11-18"
class _R:  # Antwort mit verbotenem Steuerzeichen, wie sie manche Server liefern
    content = b'<d:multistatus xmlns:d="DAV:"><d:response><d:href>/a</d:href><d:propstat><d:prop><d:displayname>A\x0bB&#11;C</d:displayname></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>'
    url = "http://x/"; status_code = 207; headers = {}
assert dav.Dav.multistatus(_R)[0][1]["{DAV:}displayname"].text == "ABC"
assert dav.parse(dav.serialize(dav.parse(ics)[0]))[0].find("VEVENT")[0].get("SUMMARY") == ev.get("SUMMARY")
assert dav.clean_etag('W/"abc-gzip"') == '"abc"' and dav.clean_etag('"abc"') == '"abc"' and dav.clean_etag("") == ""
assert dav.to_utc("2026-11-18T15:00", "Europe/Berlin") == "20261118T140000Z"
assert dav.to_utc("2026-07-01T15:00", "Europe/Berlin") == "20260701T130000Z"
secret = crypto.totp_new()
assert crypto.totp_verify(secret, crypto.totp_code(secret, int(time.time()) // 30)) is not None
assert crypto.check_pw("geheim-geheim", crypto.hash_pw("geheim-geheim")) and not crypto.check_pw("x", crypto.hash_pw("y"))
print("Parser und Krypto: ok")

# ---------- DAV-Werkzeuge gegen Test-Server ----------
fake_dav.start(8766)
def add(name, perms=(1, 1, 0, 0), pw="geheim"):
    db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,?,?,?,?,?)",
         (name, name.title(), "dav", json.dumps({"username": "u", "caldav_url": "http://127.0.0.1:8766/dav/",
          "carddav_url": "http://127.0.0.1:8766/dav/"}), crypto.enc(pw), *perms, time.time()))
add("cloud"); add("nurlesen", (1, 0, 0, 0)); add("falsch", pw="nope")
T = tools
cl = T.calendar_list("cloud")
assert [(c["name"], c["quelle"], c["rechte"]) for c in cl["kalender"]] == [
    ("Privat", "eigene", "lesen und schreiben"), ("Termine", "Gruppe Kollegium", "nur lesen")], cl
assert any("Gruppen/Freigaben laut Server: 2" in t for t in cl["suche"]) and any("/dav/principals/weg/" in t for t in cl["suche"]), cl
fake_dav.STORE["/dav/cal/kuk/termine/konf.ics"] = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:k1\r\nSUMMARY:Lehrerkonferenz\r\nDTSTART:20261125T140000Z\r\nDTEND:20261125T160000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
ge = T.calendar_events("cloud", "2026-11-25", "2026-11-26")
assert ge["kalender_abgefragt"] == 2 and ge["termine"][0]["summary"] == "Lehrerkonferenz" and ge["termine"][0]["quelle"] == "Gruppe Kollegium" and ge["termine"][0]["start"] == "2026-11-25T15:00", ge
del fake_dav.STORE["/dav/cal/kuk/termine/konf.ics"]
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,0,0,0,?)",
     ("direkt", "Direkt", "dav", json.dumps({"username": "u", "caldav_url": "http://127.0.0.1:8766/dav/cal/extern/direkt", "carddav_url": ""}), crypto.enc("geheim"), time.time()))
dl = T.calendar_list("direkt")["kalender"]
assert dl[0]["name"] == "Direkt" and dl[0]["quelle"] == "eingetragene Adresse" and {c["name"] for c in dl} == {"Direkt", "Privat", "Termine"}, dl
db.x("DELETE FROM services WHERE name='direkt'")
r = T.calendar_create_event("cloud", "Privat", "Zahnarzt; Kontrolle", "2026-11-20T09:30", "2026-11-20T10:00", location="Praxis")
url = r["url"]
evs = T.calendar_events("cloud", "2026-11-01", "2026-12-01")["termine"]
assert len(evs) == 1 and evs[0]["summary"] == "Zahnarzt; Kontrolle" and evs[0]["start"] == "2026-11-20T09:30", evs
T.calendar_update_event("cloud", url, summary="Zahnarzt", start="2026-11-21T09:30", end="2026-11-21T10:00")
evs = T.calendar_events("cloud", "2026-11-01", "2026-12-01")["termine"]
assert evs[0]["summary"] == "Zahnarzt" and evs[0]["start"].startswith("2026-11-21"), evs
last = db.one("SELECT id FROM audit WHERE undo IS NOT NULL ORDER BY id DESC")["id"]
actions.undo(last)
assert T.calendar_events("cloud", "2026-11-01", "2026-12-01")["termine"][0]["summary"] == "Zahnarzt; Kontrolle"
p = T.calendar_delete_event("cloud", url)
assert p["status"] == "wartet_auf_freigabe" and len(T.calendar_events("cloud", "2026-11-01", "2026-12-01")["termine"]) == 1
res = actions.execute(p["action_id"], "chat")
assert T.calendar_events("cloud", "2026-11-01", "2026-12-01")["termine"] == []
actions.undo(res["log_id"])
assert len(T.calendar_events("cloud", "2026-11-01", "2026-12-01")["termine"]) == 1
try:
    actions.execute(p["action_id"], "chat"); raise SystemExit("doppelte Ausführung möglich!")
except actions.ActionError:
    pass
r = T.calendar_create_event("cloud", "Privat", "Urlaub", "2026-12-24", "2026-12-26", all_day=True)
day = lambda a, b: [e["summary"] for e in T.calendar_events("cloud", a, b)["termine"] if e["all_day"]]
assert day("2026-12-27", "2026-12-28") == [] and day("2026-12-23", "2026-12-24") == []      # Tagesgrenzen
assert day("2026-12-26", "2026-12-27") == ["Urlaub"] and day("2026-12-24", "2026-12-25") == ["Urlaub"]
ue = [e for e in T.calendar_events("cloud", "2026-12-01", "2027-01-01")["termine"] if e["all_day"]][0]
assert (ue["start"], ue["end"]) == ("2026-12-24", "2026-12-26"), ue
raw = fake_dav.STORE[urlparse(r["url"]).path]
assert "DTSTART;VALUE=DATE:20261224" in raw and "DTEND;VALUE=DATE:20261227" in raw

r = T.calendar_create_event("cloud", "Privat", "Klavier", "2027-03-02T16:00", "2027-03-02T17:30", rrule="FREQ=WEEKLY;BYDAY=TU")
raw = fake_dav.STORE[urlparse(r["url"]).path]
assert "BEGIN:VTIMEZONE" in raw and "DTSTART;TZID=Europe/Berlin:20270302T160000" in raw and "RRULE:FREQ=WEEKLY;BYDAY=TU" in raw
assert "TZOFFSETTO:+0200" in raw and "BYMONTH=3;BYDAY=-1SU" in raw and "BYMONTH=10;BYDAY=-1SU" in raw
kl = [e for e in T.calendar_events("cloud", "2027-03-01", "2027-03-05")["termine"] if e["summary"] == "Klavier"][0]
assert kl["start"] == "2027-03-02T16:00" and kl["recurring"] and kl["rrule"] == "FREQ=WEEKLY;BYDAY=TU", kl
try:
    T.calendar_create_event("cloud", "Privat", "x", "2027-01-01T10:00", "2027-01-01T11:00", rrule="jeden Dienstag"); raise SystemExit("Regel ungeprüft")
except tools.ToolError:
    pass
del fake_dav.STORE[urlparse(r["url"]).path]
assert dav.vtimezone("Asia/Tokyo", 2027).children[0].get("TZOFFSETTO") == "+0900"
ny = dav.serialize(dav.vtimezone("America/New_York", 2027))
assert "BYMONTH=3;BYDAY=2SU" in ny and "BYMONTH=11;BYDAY=1SU" in ny and "TZOFFSETTO:-0400" in ny, ny
c = T.contacts_create("cloud", "Erika Mustermann", "Kontakte", ["erika@example.org"], ["+49 40 123"], "Muster GmbH",
                      birthday="1980-05-17", street="Musterweg 1", postal_code="12345", city="Musterstadt")
k0 = T.contacts_search("cloud", "erika", "Kontakte")["kontakte"][0]
assert k0["birthday"] == "1980-05-17" and k0["addresses"] == ["Musterweg 1, Musterstadt, 12345"], k0
T.contacts_update("cloud", c["url"], city="Hamburg", street="Neuer Weg 2", postal_code="20095", birthday="")
k0 = T.contacts_search("cloud", "erika", "Kontakte")["kontakte"][0]
assert k0["birthday"] == "" and k0["addresses"] == ["Neuer Weg 2, Hamburg, 20095"] and k0["org"] == "Muster GmbH", k0
found = T.contacts_search("cloud", "erika", "Kontakte")
assert found["gesamt"] == 1 and found["kontakte"][0]["org"] == "Muster GmbH"
T.contacts_update("cloud", c["url"], phones=["+49 40 999"], note_text="Stammkundin")
k = T.contacts_search("cloud", "stammkundin", "Kontakte")["kontakte"][0]
assert k["phones"] == ["+49 40 999"] and k["emails"] == ["erika@example.org"], k
fake_dav.STORE["/dav/card/u/contacts/grp.vcf"] = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:g1\r\nFN:Familie\r\nX-ADDRESSBOOKSERVER-KIND:group\r\nEND:VCARD\r\n"
fake_dav.STORE["/dav/card/u/contacts/foto.vcf"] = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:f1\r\nFN:Max Foto\r\nitem1.EMAIL;type=INTERNET:max@example.org\r\nPHOTO;ENCODING=b:" + "A" * 400 + "\r\nEND:VCARD\r\n"
p = T.contacts_copy("cloud", "cloud", "Kontakte", "Alt")
assert "3 Kontakt" in p["preview"], p
res = actions.execute(p["action_id"], "chat")
assert res["neu"] == 2 and res["gruppen_ausgelassen"] == 1, res
assert "A" * 400 in fake_dav.STORE["/dav/card/u/alt/f1.vcf"].replace("\r\n ", "")
assert "PHOTO" in T.contacts_raw("cloud", "http://127.0.0.1:8766/dav/card/u/contacts/foto.vcf")["vcard"]
res2 = actions.execute(T.contacts_copy("cloud", "cloud", "Kontakte", "Alt")["action_id"], "chat")
assert res2["neu"] == 0 and res2["uebersprungen_weil_vorhanden"] == 2, res2
actions.undo(res["log_id"])
assert not [k for k in fake_dav.STORE if k.startswith("/dav/card/u/alt/")]
for i in range(3):  # dieselbe Person dreimal in der Quelle: nur eine Kopie darf entstehen
    fake_dav.STORE[f"/dav/card/u/contacts/dup{i}.vcf"] = f"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:dup-{i}\r\nFN:Doppelt Gemoppelt\r\nTEL:123\r\nEND:VCARD\r\n"
res3 = actions.execute(T.contacts_copy("cloud", "cloud", "Kontakte", "Alt")["action_id"], "chat")
assert res3["neu"] == 3 and res3["uebersprungen_weil_vorhanden"] == 2, res3
actions.undo(res3["log_id"])
for i in range(3):
    del fake_dav.STORE[f"/dav/card/u/contacts/dup{i}.vcf"]
for bad, exc in ((lambda: T.calendar_create_event("nurlesen", "Privat", "x", "2026-01-01T10:00", "2026-01-01T11:00"), tools.ToolError),
                 (lambda: T.calendar_list("falsch"), tools.ToolError),
                 (lambda: T.calendar_update_event("cloud", "http://evil.example/x.ics", summary="x"), tools.ToolError),
                 (lambda: T.mail_folders("cloud"), tools.ToolError)):
    try:
        bad(); raise SystemExit("Schutz greift nicht")
    except exc:
        pass
db.set_user_field(1, confirm_web=1)
p = T.contacts_delete("cloud", [c["url"]])
try:
    actions.execute(p["action_id"], "chat"); raise SystemExit("Web-Freigabe umgangen")
except actions.ActionError:
    pass
actions.execute(p["action_id"], "web")
assert T.contacts_search("cloud", "erika", "Kontakte")["gesamt"] == 0
db.set_user_field(1, confirm_web=0)
# Dauer statt Endzeit (IServ), Freigabe-Bezeichnung
iv = dav.parse("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:d\r\nSUMMARY:Konferenz\r\nDTSTART:20261118T133000Z\r\nDURATION:PT1H30M\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nUID:e\r\nSUMMARY:Fahrt\r\nDTSTART;VALUE=DATE:20261112\r\nDURATION:P8D\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")[0].find("VEVENT")
a1, a2 = dav.event_summary(iv[0], "Europe/Berlin"), dav.event_summary(iv[1], "Europe/Berlin")
assert (a1["start"], a1["end"]) == ("2026-11-18T14:30", "2026-11-18T16:00"), a1
assert (a2["start"], a2["end"], a2["all_day"]) == ("2026-11-12", "2026-11-19", True), a2

# ---------- Nextcloud Deck gegen Test-Server ----------
import fake_deck
fake_deck.start(8768)
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,1,0,0,?)",
     ("nc", "NC", "dav", json.dumps({"username": "mia", "preset": "nextcloud", "base_url": "http://127.0.0.1:8768",
      "caldav_url": "http://127.0.0.1:8766/dav/", "carddav_url": "", "files": True, "planner": True, "ledger": True}),
      crypto.enc("geheim"), time.time()))
b = T.deck_boards("nc")["boards"]
assert b[0]["titel"] == "Next Deck" and b[0]["labels"][0]["titel"] == "Wichtig" and b[0]["darf_bearbeiten"], b
k = T.deck_create_card("nc", 1, 10, "Release 2.3 vorbereiten", "Changelog schreiben", due="2026-11-27", label_ids=[5], assign=["mia"])
kid = k["karte"]["id"]
assert k["karte"]["faellig"] == "2026-11-27T23:59" and k["karte"]["labels"][0]["titel"] == "Wichtig" and k["karte"]["zugewiesen"] == ["mia"], k
assert fake_deck.CARDS[kid]["duedate"] == "2026-11-27T22:59:00+00:00"           # 23:59 Berlin = 22:59 UTC
ks = T.deck_create_card("nc", 1, 10, "Sommer", due="2026-07-01T09:00")           # Sommerzeit: zwei Stunden Abstand
assert fake_deck.CARDS[ks["karte"]["id"]]["duedate"] == "2026-07-01T07:00:00+00:00" and ks["karte"]["faellig"] == "2026-07-01T09:00"
T.action_undo(ks["log_id"])
bd = T.deck_board("nc", 1)["stapel"]
assert [s["titel"] for s in bd] == ["Offen", "Erledigt"] and bd[0]["karten"][0]["titel"] == "Release 2.3 vorbereiten", bd
u = T.deck_update_card("nc", 1, 10, kid, title="Release 2.3", due="2026-12-01T10:00", done=True, remove_label_ids=[5])
assert u["karte"]["titel"] == "Release 2.3" and u["karte"]["faellig"] == "2026-12-01T10:00" and u["karte"]["erledigt"] and not u["karte"]["labels"], u
assert u["karte"]["beschreibung"] == "Changelog schreiben"                    # unveränderte Felder bleiben
T.action_undo(u["log_id"])
back = T.deck_card("nc", 1, 10, kid)
assert back["titel"] == "Release 2.3 vorbereiten" and back["faellig"] == "2026-11-27T23:59" and not back["erledigt"], back
mv = T.deck_move_card("nc", 1, 10, kid, 11)
assert fake_deck.CARDS[kid]["stackId"] == 11
T.action_undo(mv["log_id"]); assert fake_deck.CARDS[kid]["stackId"] == 10
d1 = T.deck_update_card("nc", 1, 10, kid, done=True); stamp = fake_deck.CARDS[kid]["done"]
assert d1["karte"]["erledigt"] and isinstance(stamp, str) and d1["karte"]["beschreibung"] == "Changelog schreiben" and d1["karte"]["faellig"] == "2026-11-27T23:59"
time.sleep(1.1); T.deck_update_card("nc", 1, 10, kid, done=True, title="Release 2.3 vorbereiten")
assert fake_deck.CARDS[kid]["done"] == stamp                                   # Zeitpunkt bleibt erhalten
assert not T.deck_update_card("nc", 1, 10, kid, done=False)["karte"]["erledigt"] and fake_deck.CARDS[kid]["done"] is None
db.x("UPDATE services SET config=json_set(config,'$.deck',json('false')) WHERE name='nc'")
try:
    T.deck_boards("nc"); raise SystemExit("Deck-Schalter greift nicht")
except tools.ToolError as e:
    assert "abgeschaltet" in str(e)
assert T.list_services()["dienste"][[d["service"] for d in T.list_services()["dienste"]].index("nc")]["deck"] is False
db.x("UPDATE services SET config=json_set(config,'$.deck',json('true')) WHERE name='nc'")
T.deck_comment("nc", kid, "Bitte bis Freitag.")
assert T.deck_card("nc", 1, 10, kid)["kommentar_liste"][0]["text"] == "Bitte bis Freitag."
assert T.deck_create_stack("nc", 1, "Warten")["titel"] == "Warten"
pd = T.deck_delete_card("nc", 1, 10, kid)
assert "Release 2.3 vorbereiten" in pd["preview"] and kid in fake_deck.CARDS
T.action_confirm(pd["action_id"]); assert kid not in fake_deck.CARDS
k2 = T.deck_create_card("nc", 1, 10, "Kurz"); T.action_undo(k2["log_id"]); assert not fake_deck.CARDS
# Boards, Labels, Board-Wechsel, Fälligkeits-Überblick (3.5)
nb = T.deck_create_board("nc", "Projekte", "#1E88E5")
pb = nb["board_id"]; assert fake_deck.BOARDS[pb]["color"] == "1e88e5" and nb["titel"] == "Projekte"
try:
    T.deck_create_board("nc", "Falsch", "blau"); raise SystemExit("Farbprüfung fehlt")
except tools.ToolError:
    pass
ps = T.deck_create_stack("nc", pb, "Aktiv")["stapel_id"]
assert fake_deck.STACKS[ps]["boardId"] == pb
lb = T.deck_create_label("nc", pb, "Wichtig", "00ff00")
assert lb["status"] == "angelegt" and T.deck_create_label("nc", pb, "wichtig ")["status"] == "vorhanden"
assert T.deck_update_label("nc", pb, lb["label_id"], color="0000ff")["farbe"] == "0000ff"
assert T.deck_update_board("nc", pb, title="Projekte 2027")["titel"] == "Projekte 2027"
assert [b for b in T.deck_boards("nc")["boards"] if b["id"] == pb][0]["labels"][0]["farbe"] == "0000ff"
# echter Board-Wechsel: Label „Wichtig“ wird auf das gleichnamige im Ziel umgehängt
mk = T.deck_create_card("nc", 1, 10, "Umzug", "Text", due="2026-11-20T10:00", label_ids=[5], assign=["mia"])["karte"]["id"]
mv2 = T.deck_move_card("nc", 1, 10, mk, ps, target_board_id=pb)
assert mv2["art"] == "in anderes Board verschoben" and fake_deck.CARDS[mk]["stackId"] == ps, mv2
assert fake_deck.CARDS[mk]["_labels"] == {lb["label_id"]} and mv2["labels_uebernommen"] == ["Wichtig"], fake_deck.CARDS[mk]
T.action_undo(mv2["log_id"]); assert fake_deck.CARDS[mk]["stackId"] == 10
# Deck lässt keinen Board-Wechsel zu: Kopie im Ziel, Original archiviert, Rückgängig stellt es wieder her
fake_deck.CROSS_MOVE[0] = False
mv3 = T.deck_move_card("nc", 1, 10, mk, ps, target_board_id=pb)
nk = mv3["karte_id"]
assert mv3["art"].startswith("als Kopie") and fake_deck.CARDS[mk]["archived"] and fake_deck.CARDS[nk]["stackId"] == ps, mv3
assert fake_deck.CARDS[nk]["_users"] == {"mia"} and fake_deck.CARDS[nk]["duedate"] == fake_deck.CARDS[mk]["duedate"]
assert "Next Deck" in fake_deck.COMMENTS[nk][0]["message"]
T.action_undo(mv3["log_id"]); assert nk not in fake_deck.CARDS and not fake_deck.CARDS[mk]["archived"]
fake_deck.CROSS_MOVE[0] = True
# Überblick über alle Boards
import datetime as _dt
soon = (_dt.datetime.now() + _dt.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
late = (_dt.datetime.now() + _dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M")
c_soon = T.deck_create_card("nc", pb, ps, "Bald", due=soon)["karte"]["id"]
c_late = T.deck_create_card("nc", pb, ps, "Später", due=late)["karte"]["id"]
c_none = T.deck_create_card("nc", pb, ps, "Ohne Datum")["karte"]["id"]
c_done = T.deck_create_card("nc", 1, 11, "Im Erledigt-Stapel", due=soon)["karte"]["id"]
ov = T.deck_due_cards("nc", days=7, include_undated=True)
ids = [r["id"] for r in ov["karten"]]
assert ids == [mk, c_soon] and ov["ueberfaellig"] == 1 and ov["karten"][0]["ueberfaellig"], ov
assert ov["karten"][1]["board"] == "Projekte 2027" and ov["karten"][1]["stapel"] == "Aktiv"
assert [r["id"] for r in ov["ohne_faelligkeit"]["Projekte 2027"]] == [c_none], ov
assert [r["id"] for r in T.deck_due_cards("nc", days=60, board_ids=[pb])["karten"]] == [c_soon, c_late]
assert c_done in [r["id"] for r in T.deck_due_cards("nc", skip_stacks=[])["karten"]]
assert T.deck_update_board("nc", pb, archived=True)["archiviert"] and T.deck_due_cards("nc")["karten"][0]["id"] == mk
for k in (mk, c_soon, c_late, c_none, c_done):
    del fake_deck.CARDS[k]
for bad in (lambda: T.deck_boards("cloud"), lambda: T.deck_create_card("nurlesen", 1, 10, "x"), lambda: T.deck_card("nc", 1, 10, 999)):
    try:
        bad(); raise SystemExit("Deck-Schutz greift nicht")
    except tools.ToolError:
        pass
assert T.list_services()["dienste"][[d["service"] for d in T.list_services()["dienste"]].index("nc")]["deck"] is True

# ---------- Nextcloud-Dateien gegen Test-Server ----------
FS = fake_deck.FILES
ls = T.files_list("nc", "/")["eintraege"]
assert [(e["name"], e["art"]) for e in ls] == [("Claude", "ordner"), ("Dokumente", "ordner"), ("notiz.txt", "datei")], ls
assert T.files_read("nc", "/notiz.txt")["text"] == "Hallo aus der Cloud"
assert T.files_read("nc", "Dokumente/Vertrag 2026.txt")["text"] == "Vertragstext"          # Leerzeichen im Namen
sr = T.files_search("nc", "vertrag")["treffer"]
assert len(sr) == 1 and sr[0]["pfad"] == "/Dokumente/Vertrag 2026.txt", sr
w1 = T.files_write("nc", "Projekte/2026/Plan.md", "# Plan\n\nGrüße")
assert FS["/Projekte/2026/Plan.md"].decode() == "# Plan\n\nGrüße" and "/Projekte/2026" in fake_deck.DIRS
try:
    T.files_write("nc", "Projekte/2026/Plan.md", "anders"); raise SystemExit("Überschreiben ohne Erlaubnis")
except tools.ToolError as e:
    assert "gibt es schon" in str(e)
w2 = T.files_write("nc", "Projekte/2026/Plan.md", "Version 2", overwrite=True)
assert FS["/Projekte/2026/Plan.md"] == b"Version 2"
T.action_undo(w2["log_id"]); assert FS["/Projekte/2026/Plan.md"].decode() == "# Plan\n\nGrüße"
mvf = T.files_move("nc", "Projekte/2026/Plan.md", "Projekte/2026/Jahresplan.md")
assert "/Projekte/2026/Jahresplan.md" in FS and "/Projekte/2026/Plan.md" not in FS
T.action_undo(mvf["log_id"]); assert "/Projekte/2026/Plan.md" in FS and "/Projekte/2026/Jahresplan.md" not in FS
cp = T.files_move("nc", "notiz.txt", "Dokumente/notiz-kopie.txt", copy=True)
assert "/notiz.txt" in FS and "/Dokumente/notiz-kopie.txt" in FS
try:
    T.files_move("nc", "notiz.txt", "Dokumente/notiz-kopie.txt"); raise SystemExit("Ziel überschrieben")
except tools.ToolError as e:
    assert "gibt es schon" in str(e), e
T.action_undo(cp["log_id"]); assert "/Dokumente/notiz-kopie.txt" not in FS
fd = T.files_delete("nc", "Projekte/2026/Plan.md")
assert "/Projekte/2026/Plan.md" in fd["preview"] and "/Projekte/2026/Plan.md" in FS
T.action_confirm(fd["action_id"]); assert "/Projekte/2026/Plan.md" not in FS
T.action_undo(w1["log_id"]) if False else None
for bad in (lambda: T.files_read("nc", "../../etc/passwd"), lambda: T.files_read("nc", "gibtsnicht.txt"),
            lambda: T.files_delete("nc", "/"), lambda: T.files_list("cloud", "/"), lambda: T.files_write("nurlesen", "x.txt", "x")):
    try:
        bad(); raise SystemExit("Datei-Schutz greift nicht")
    except tools.ToolError:
        pass
# Beschränkung auf einen Ordner
db.x("UPDATE services SET config=json_set(config,'$.files_root','Claude') WHERE name='nc'")
assert [e["name"] for e in T.files_list("nc", "/")["eintraege"]] == ["intern.txt"]
assert T.files_read("nc", "intern.txt")["text"] == "nur hier"
T.files_write("nc", "neu.txt", "im Ordner"); assert FS["/Claude/neu.txt"] == b"im Ordner"
try:
    T.files_read("nc", "/notiz.txt"); raise SystemExit("Ordnerbeschränkung umgangen")
except tools.ToolError:
    pass
assert [d for d in T.list_services()["dienste"] if d["service"] == "nc"][0]["dateien_nur_in"] == "/Claude"
db.x("UPDATE services SET config=json_remove(config,'$.files_root') WHERE name='nc'")
# Datei an Deck-Karte hängen: erst verknüpfen, sonst hochladen
kk = T.deck_create_card("nc", 1, 10, "Mit Anhang")["karte"]["id"]
a1 = T.deck_attach_file("nc", 1, 10, kk, "Dokumente/Vertrag 2026.txt")
assert a1["art"] == "verknüpft" and fake_deck.SHARES[-1] == ("/Dokumente/Vertrag 2026.txt", "12", str(kk)), fake_deck.SHARES
FS["/nolink.txt"] = b"geht nur per Upload"
a2 = T.deck_attach_file("nc", 1, 10, kk, "nolink.txt")
assert a2["art"] == "als Kopie hochgeladen" and b"geht nur per Upload" in fake_deck.UPLOADS[-1] and b'name="type"' in fake_deck.UPLOADS[-1]
del fake_deck.CARDS[kk]
db.x("UPDATE services SET config=json_set(config,'$.files',json('false')) WHERE name='nc'")
try:
    T.files_list("nc", "/"); raise SystemExit("Datei-Schalter greift nicht")
except tools.ToolError as e:
    assert "nicht eingeschaltet" in str(e)
db.x("UPDATE services SET config=json_set(config,'$.files',json('true')) WHERE name='nc'")

# ---------- School Planner gegen Test-Server ----------
import fake_apps
from hub import ncapps
PC = fake_apps.COURSES
ks = T.planner_courses("nc")["kurse"]
assert [(k["name"], k["stunden"], k["naechste"], k["letzte"]) for k in ks] == [("Informatik 8a", 2, "2099-01-10", "2020-01-10"), ("Informatik 8b", 0, "", "")], ks
ll = T.planner_lessons("nc", "2020-01-01", "2020-12-31")["stunden"]
assert len(ll) == 1 and ll[0]["titel"] == "Variablen" and ll[0]["elemente"] == ["Einstieg", "Übung"] and ll[0]["stunde"] == 3, ll
full = T.planner_lesson("nc", 11)
assert full["reflexion"].startswith("Lief gut") and full["elemente"][0]["lehrerhinweis"] == "Nur 5 Minuten" and full["elemente"][0]["anhaenge"] == ["ab1.pdf"], full
rc = T.planner_recap("nc", 1)
assert [l["titel"] for l in rc["zuletzt"]] == ["Variablen"] and [l["titel"] for l in rc["als_naechstes"]] == ["Schleifen"], rc
cl = T.planner_create_lesson("nc", 2, "2026-12-01", 4, "Bedingungen", goal="if/else anwenden", description="**Plan**",
                             items=[{"title": "Einstieg", "description": "Alltagsbeispiel", "teacher_note": "Ampel zeigen", "published": True},
                                    {"title": "Erarbeitung", "teacher_note": "Partnerarbeit"}])
lid = cl["stunde_id"]; made = fake_apps.find_lesson(lid)[1]
assert made["lessonDate"] == "2026-12-01" and made["lessonSlot"] == 4 and [i["teacherNote"] for i in made["items"]] == ["Ampel zeigen", "Partnerarbeit"]
assert made["items"][0]["published"] is True and [i["sortOrder"] for i in made["items"]] == [0, 1] and cl["kurs"] == "Informatik 8b"
ul = T.planner_update_lesson("nc", lid, date="2026-12-08", slot=1)
assert (made["lessonDate"], made["lessonSlot"], made["title"]) == ("2026-12-08", 1, "Bedingungen")
T.action_undo(ul["log_id"]); assert (made["lessonDate"], made["lessonSlot"]) == ("2026-12-01", 4)
ai = T.planner_add_item("nc", lid, "Sicherung", "Merksatz", "Tafelbild fotografieren")
iid = ai["element_id"]
ui = T.planner_update_item("nc", iid, teacher_note="Heft statt Tafel", published=True, target_lesson_id=12)
it = fake_apps.find_item(iid)
assert it[0]["id"] == 12 and it[1]["teacherNote"] == "Heft statt Tafel" and it[1]["published"] is True
T.action_undo(ui["log_id"]); it = fake_apps.find_item(iid)
assert it[0]["id"] == lid and it[1]["teacherNote"] == "Tafelbild fotografieren" and it[1]["published"] is False
pa = T.planner_attach("nc", iid, path="Dokumente/Vertrag 2026.txt")
assert pa["datei"] == "Vertrag 2026.txt" and fake_apps.UPLOADS[-1][1] == "Vertrag 2026.txt" and b"Vertragstext" in fake_apps.UPLOADS[-1][2]
cp2 = T.planner_copy_lesson("nc", lid, 1, "2026-12-02", 5)
cc = fake_apps.find_lesson(cp2["stunde_id"])
assert cc[0]["name"] == "Informatik 8a" and (cc[1]["lessonDate"], cc[1]["lessonSlot"]) == ("2026-12-02", 5) and len(cc[1]["items"]) == 3
T.action_undo(cp2["log_id"]); assert fake_apps.find_lesson(cp2["stunde_id"])[1] is None
pdl = T.planner_delete("nc", item_id=iid)
assert "Sicherung" in pdl["preview"] and fake_apps.find_item(iid)[1] is not None
T.action_confirm(pdl["action_id"]); assert fake_apps.find_item(iid)[1] is None
pdl = T.planner_delete("nc", lesson_id=lid)
assert "samt 2 Elementen" in pdl["preview"]; T.action_confirm(pdl["action_id"]); assert fake_apps.find_lesson(lid)[1] is None
for bad in (lambda: T.planner_create_lesson("nc", 2, "2026-12-01", 9, "x"), lambda: T.planner_create_lesson("nc", 99, "2026-12-01", 1, "x"),
            lambda: T.planner_create_lesson("nc", 2, "morgen", 1, "x"), lambda: T.planner_lesson("nc", 4711), lambda: T.planner_courses("cloud"),
            lambda: T.planner_create_lesson("nurlesen", 1, "2026-12-01", 1, "x")):
    try:
        bad(); raise SystemExit("Planner-Schutz greift nicht")
    except tools.ToolError:
        pass
# Kursseite: nach Änderungen neu erzeugen, aber nur bei schon veröffentlichten Kursen
PB = fake_apps.PUBLISHED
assert any(c == 1 for c, _ in PB) and not any(c == 2 for c, _ in PB), PB          # 8b hat keine Kursseite: nie von allein veröffentlicht
n0 = len(PB)
up = T.planner_update_item("nc", 112, published=True)
assert up["kursseite"] == "Informatik 8a: Kursseite aktualisiert" and len(PB) == n0 + 1 and PB[-1] == (1, [111, 112]), (up, PB[-1])
T.action_undo(up["log_id"]); assert PB[-1] == (1, [111]) and fake_apps.find_item(112)[1]["published"] is False
n0 = len(PB)
pl_ = T.planner_publish_lesson("nc", 11)
assert pl_["geaendert"] == ["Übung"] and pl_["elemente_gesamt"] == 2 and pl_["kursseite_aktualisiert"] and pl_["kursseite"] == "https://kurse.example.de/1/"
assert len(PB) == n0 + 1 and PB[-1] == (1, [111, 112])                           # zwei Elemente, eine Veröffentlichung
back = T.planner_publish_lesson("nc", 11, published=False)
assert back["geaendert"] == ["Einstieg", "Übung"] and PB[-1] == (1, [])
T.action_undo(back["log_id"]); assert PB[-1] == (1, [111, 112])
fake_apps.find_item(112)[1]["published"] = False
fake_apps.PUBLISH_FAILS[0] = True
soft = T.planner_update_item("nc", 112, teacher_note="x")
assert "NICHT aktualisiert" in soft["kursseite"] and fake_apps.find_item(112)[1]["teacherNote"] == "x"       # Änderung bleibt, Hinweis kommt
try:
    T.planner_publish("nc", 1); raise SystemExit("Fehler beim Veröffentlichen verschluckt")
except tools.ToolError as e:
    assert "nicht aktualisiert" in str(e)
T.action_undo(soft["log_id"]); assert fake_apps.find_item(112)[1]["teacherNote"] == ""                        # Rückgängig trotz Seitenfehler
fake_apps.PUBLISH_FAILS[0] = False
first = T.planner_publish("nc", 2)
assert first["url"] == "https://kurse.example.de/2/" and PB[-1][0] == 2
fake_apps.COURSES[1]["publishedUrl"] = None
# Ausweichweg, wenn die App nur die Lese-Schnittstelle freigibt
import datetime as _dt
near = T.planner_create_lesson("nc", 2, _dt.date.today().isoformat(), 6, "Heute")["stunde_id"]
fake_apps.CSRF_BLOCK[0] = True; ncapps._PLAN_CACHE.clear()
lim = T.planner_courses("nc")
assert "Reflexionen fehlen" in lim["hinweis"] and lim["kurse"][0]["name"] == "Informatik 8a"
try:
    T.planner_add_item("nc", near, "x"); raise SystemExit("CSRF-Fehler nicht erkannt")
except tools.ToolError as e:
    assert "nur für die Weboberfläche" in str(e), e
fake_apps.CSRF_BLOCK[0] = False; ncapps._PLAN_CACHE.clear()

# ---------- NextLedger gegen Test-Server ----------
LG = fake_apps.L
ov = T.ledger_overview("nc")
assert ov["einnahmen_eur"] == 1190.0 and ov["ausgaben_eur"] == 23.8 and ov["offen_summe_eur"] == 1190.0 and ov["offene_rechnungen"][0]["kunde"] == "Beispiel GmbH", ov
assert T.ledger_customers("nc", "beisp")["kunden"][0]["ansprechperson"] == "Jana Beispiel"
assert T.ledger_cases("nc")["vorgaenge"][0]["name"] == "Relaunch"
dv = T.ledger_document("nc", "invoice", 9)
assert dv["nummer"] == "RE-2026-001" and dv["positionen"][0]["einzelpreis_eur"] == 1000.0 and dv["steuersatz_prozent"] == 19.0, dv
assert T.ledger_invoices("nc", status="paid")["rechnungen"] == [] and len(T.ledger_invoices("nc", status="open")["rechnungen"]) == 1
nk = T.ledger_create_customer("nc", "Musterfirma", "Max Muster", city="Hamburg", email="max@muster.de")
nv = T.ledger_create_case("nc", nk["kunde_id"], "Website")
pi = T.ledger_create_invoice("nc", nv["vorgang_id"], [{"name": "Beratung", "quantity": 3, "unit_price_eur": 95.5, "description": "Workshop"},
                                                       {"name": "Pauschale", "quantity": 1, "unit_price_eur": 10}],
                             issue_date="2026-11-20", due_date="2026-12-04")
assert "Musterfirma" in pi["preview"] and "Netto 296.50 EUR" in pi["preview"] and "USt 19 % 56.34 EUR" in pi["preview"] and "Gesamt 352.84 EUR" in pi["preview"], pi["preview"]
assert len(LG["invoices"]) == 1                                                  # noch nichts angelegt
ri = T.action_confirm(pi["action_id"])
inv = LG["invoices"][-1]
assert ri["nummer"] == inv["number"] and (inv["subtotalCents"], inv["taxCents"], inv["totalCents"], inv["status"]) == (29650, 5634, 35284, "open")
assert inv["customerId"] == nk["kunde_id"] and ncapps.day(inv["issueDate"], "Europe/Berlin") == "2026-11-20" and ncapps.day(inv["dueDate"], "Europe/Berlin") == "2026-12-04"
rows = LG["items"]["invoices"][inv["id"]]
assert [(r["name"], r["quantity"], r["unitPriceCents"], r["totalCents"], r["positionType"]) for r in rows] == [("Beratung", 3, 9550, 28650, "custom"), ("Pauschale", 1, 1000, 1000, "custom")]
LG["tax"]["isSmallBusiness"] = True
po = T.ledger_create_offer("nc", nv["vorgang_id"], [{"name": "Konzept", "quantity": 2, "unit_price_eur": 400}], valid_until="2026-12-31")
assert "keine Umsatzsteuer (Kleinunternehmer)" in po["preview"] and "Gesamt 800.00 EUR" in po["preview"]
T.action_confirm(po["action_id"]); assert LG["offers"][-1]["status"] == "draft" and LG["offers"][-1]["taxCents"] == 0
LG["tax"]["isSmallBusiness"] = False
st = T.ledger_set_invoice_status("nc", 9, "paid")
i9 = next(i for i in LG["invoices"] if i["id"] == 9)
assert i9["status"] == "paid" and i9["greetingText"] == "Hallo" and i9["totalCents"] == 119000 and i9["number"] == "RE-2026-001", i9   # nichts geleert
T.action_undo(st["log_id"]); assert i9["status"] == "open"
bk = T.ledger_add_booking("nc", "expense", "Domain", 14.28, "2026-11-19", receipt_path="notiz.txt")
ex = LG["expenses"][-1]
assert ex["amountCents"] == 1428 and ncapps.day(ex["bookedAt"], "Europe/Berlin") == "2026-11-19" and fake_apps.UPLOADS[-1][0] == "expense" and bk["hinweis"] == ""
T.action_undo(bk["log_id"]); assert all(e["name"] != "Domain" for e in LG["expenses"])
T.ledger_add_booking("nc", "income", "Honorar", 500, "2026-11-19"); assert LG["incomes"][-1]["status"] == "paid"
assert T.ledger_bookings("nc", "incomes")["summe_eur"] == 1690.0
sp = T.ledger_save_pdf("nc", "invoice", 9)
assert sp["pfad"] == "/NextLedger/Export/Rechnung-RE-2026-001.pdf" and fake_deck.FILES[sp["pfad"]].startswith(b"%PDF")
for bad in (lambda: T.ledger_create_invoice("nc", 999, [{"name": "x", "quantity": 1, "unit_price_eur": 1}]),
            lambda: T.ledger_create_invoice("nc", 5, []), lambda: T.ledger_create_invoice("nc", 5, [{"name": "x", "quantity": 1.5, "unit_price_eur": 1}]),
            lambda: T.ledger_set_invoice_status("nc", 9, "storniert"), lambda: T.ledger_overview("cloud"),
            lambda: T.ledger_create_customer("nurlesen", "x")):
    try:
        bad(); raise SystemExit("Ledger-Schutz greift nicht")
    except tools.ToolError:
        pass
db.x("UPDATE services SET config=json_set(config,'$.ledger',json('false'),'$.planner',json('false')) WHERE name='nc'")
for bad in (lambda: T.ledger_overview("nc"), lambda: T.planner_courses("nc")):
    try:
        bad(); raise SystemExit("App-Schalter greift nicht")
    except tools.ToolError as e:
        assert "nicht eingeschaltet" in str(e)
db.x("UPDATE services SET config=json_set(config,'$.ledger',json('true'),'$.planner',json('true')) WHERE name='nc'")
# ---------- Kochbuch gegen Test-Server ----------
import fake_kitchen as FK
db.x("UPDATE services SET config=json_set(config,'$.cookbook',json('true'),'$.familytable',json('true')) WHERE name='nc'")
lst = T.cookbook_recipes("nc")
assert [r["name"] for r in lst["rezepte"]] == ["Pfannkuchen", "Spaghetti Bolognese"] and lst["gesamt"] == 2, lst
assert lst["rezepte"][1]["schlagworte"] == ["nudeln", "Klassiker", "kinder"]
assert [r["name"] for r in T.cookbook_recipes("nc", query="bolo")["rezepte"]] == ["Spaghetti Bolognese"]
assert [r["name"] for r in T.cookbook_recipes("nc", category="suess")["rezepte"]] == ["Pfannkuchen"]
full = T.cookbook_recipes("nc", details=True)["rezepte"]
assert full[1]["zubereitung"] == ["Hack anbraten", "Tomaten dazu, köcheln"] and full[1]["vorbereitung_min"] == 15 and full[1]["kochen_min"] == 60
rv = T.cookbook_recipe("nc", "85")
assert rv["zutaten"][0] == "500g Spaghetti" and rv["bild"] is True and rv["link"].endswith("/index.php/apps/cookbook/#/recipe/85"), rv
cats = T.cookbook_categories("nc")
assert {"name": "Pasta", "rezepte": 1} in cats["kategorien"] and not any(c["name"] == "*" for c in cats["kategorien"])
up = T.cookbook_update_recipe("nc", "85", ingredients=["500 g Spaghetti", "400 g Rinderhack", "1 Dose Tomaten (400 g)"],
                              keywords=["Nudeln", "Klassiker", "Kinder"], total_minutes=75, category="Pasta")
assert up["geaendert"] == ["Zutaten", "Gesamtzeit", "Schlagworte"], up                    # Kategorie war schon so
r85 = FK.RECIPES["85"]
assert r85["recipeIngredient"][1] == "400 g Rinderhack" and r85["totalTime"] == "PT1H15M" and r85["keywords"] == "Nudeln,Klassiker,Kinder"
assert r85["image"] == "https://example.org/bolo.jpg" and r85["recipeInstructions"][0] == {"@type": "HowToStep", "text": "Hack anbraten"}
assert T.cookbook_update_recipe("nc", "85", category="Pasta")["status"] == "unverändert"
T.action_undo(up["log_id"]); assert FK.RECIPES["85"]["recipeIngredient"][1] == "400 g Hackfleisch" and FK.RECIPES["85"]["totalTime"] is None
assert T.cookbook_update_recipe("nc", "86", cook_minutes=0)["geaendert"] == ["Kochzeit"] and FK.RECIPES["86"]["cookTime"] is None
cr = T.cookbook_create_recipe("nc", "Ofengemüse", ["2 Paprika", "500 g Kartoffeln"], ["Schneiden", "Backen"], servings=3,
                              cook_minutes=40, category="Gemüse", keywords="vegetarisch, schnell")
newr = FK.RECIPES[cr["id"]]
assert newr["recipeYield"] == 3 and newr["cookTime"] == "PT0H40M" and newr["keywords"] == "vegetarisch,schnell" and newr["image"] == ""
try:
    T.cookbook_create_recipe("nc", "Ofengemüse", ["x"], ["y"]); raise SystemExit("Doppeltes Rezept angelegt")
except tools.ToolError as e:
    assert "already exists" in str(e), e
T.action_undo(cr["log_id"]); assert cr["id"] not in FK.RECIPES
imp = T.cookbook_import_recipe("nc", "https://example.org/linsen")
assert imp["name"] == "Linsensuppe" and imp["status"] == "importiert"
rn = T.cookbook_rename_category("nc", "suess", "Süßes")
assert FK.RECIPES["86"]["recipeCategory"] == "Süßes" and rn["status"] == "umbenannt"
T.action_undo(rn["log_id"]); assert FK.RECIPES["86"]["recipeCategory"] == "suess"
mg = T.cookbook_rename_category("nc", "suess", "Pasta"); assert mg["status"] == "zusammengelegt" and "log_id" not in mg   # kein Rückgängig
FK.RECIPES["86"]["recipeCategory"] = "suess"
dl = T.cookbook_delete_recipe("nc", imp["id"])
assert "Linsensuppe" in dl["preview"] and imp["id"] in FK.RECIPES
T.action_confirm(dl["action_id"]); assert imp["id"] not in FK.RECIPES
for bad in (lambda: T.cookbook_recipe("nc", "4711"), lambda: T.cookbook_import_recipe("nc", "linsen.de"),
            lambda: T.cookbook_update_recipe("nurlesen", "85", name="x"), lambda: T.cookbook_rename_category("nc", "Gibtsnicht", "x"),
            lambda: T.cookbook_update_recipe("nc", "85", name=" "), lambda: T.cookbook_recipes("cloud")):
    try:
        bad(); raise SystemExit("Kochbuch-Schutz greift nicht")
    except tools.ToolError:
        pass

# ---------- Familytable gegen Test-Server ----------
import datetime as _dt
mon = _dt.date.today() + _dt.timedelta(days=7 - _dt.date.today().weekday())       # nächster Montag
d1, d2, d3 = mon.isoformat(), (mon + _dt.timedelta(days=1)).isoformat(), (mon + _dt.timedelta(days=2)).isoformat()
ov = T.family_overview("nc")["familien"][0]
assert ov["name"] == "Familie Muster" and ov["ich_bin_elternteil"] and ov["kochbuch_von"] == "Anna"
assert ov["mahlzeiten"] == ["Mittagessen (0)", "Abendessen (1)"] and ov["abstimmung_bis"] == "Freitag 18:00 der Vorwoche" and ov["einkaufstag"] == "Samstag 10:00"
assert {"name": "Lena", "uid": "lena", "rolle": "Kind"} in ov["mitglieder"]
assert [r["name"] for r in T.family_recipes("nc", "spag")["rezepte"]] == ["Spaghetti Bolognese"]
assert T.family_recipes("nc", "pfann", details=True)["rezepte"][0]["zutaten"] == ["1 l Milch", "3 Eier"]
pp = T.family_propose("nc", [{"date": d1, "meal": "Abendessen", "title": "Pizza"}, {"date": d1, "meal": 1, "recipe_id": "85"},
                             {"date": d2, "meal": "abendessen", "recipe_id": "86"}])
assert [p["titel"] for p in pp["vorschlaege"]] == ["Pizza", "Spaghetti Bolognese", "Pfannkuchen"] and len(FK.PROPOSALS) == 3
pizza = pp["vorschlaege"][0]["id"]
FK.PROPOSALS[pizza]["voters"].discard("alex")                                     # Alex hatte (noch) nicht für Pizza gestimmt
again = T.family_propose("nc", [{"date": d1, "meal": "Abendessen", "title": "pizza"}])
assert again["vorschlaege"][0]["war_schon_da"] and "alex" in FK.PROPOSALS[pizza]["voters"] and len(FK.PROPOSALS) == 3
T.action_undo(again["log_id"]); assert pizza in FK.PROPOSALS and "alex" not in FK.PROPOSALS[pizza]["voters"]   # nur die Stimme zurück
vt = T.family_vote("nc", pizza, member="Fuchs")
assert "lena" in FK.PROPOSALS[pizza]["voters"] and vt["stimmen"] == 1
T.action_undo(vt["log_id"]); assert "lena" not in FK.PROPOSALS[pizza]["voters"]
T.family_vote("nc", pizza); T.family_vote("nc", pizza, member="anna")
pl = T.family_plan("nc", week=d1)
abend = pl["tage"][0]["mahlzeiten"][1]
assert abend["mahlzeit"] == "Abendessen (1)" and abend["vorschlaege"][0]["titel"] == "Pizza" and abend["vorschlaege"][0]["spitzenreiter"]
assert sorted(abend["vorschlaege"][0]["von"]) == ["Alex", "Anna"] and pl["woche"] == T.family_plan("nc", week=pl["woche"])["woche"]
assert len(T.family_plan("nc", week=d1, only_open=True)["tage"]) == 7
dc = T.family_decide("nc", d1, "Abendessen", recipe_id="85")
assert FK.DECISIONS[(d1, 1)]["title"] == "Spaghetti Bolognese" and "family_shopping_sync" in dc["hinweis"]
dc2 = T.family_decide("nc", d1, "Abendessen", proposal_id=pizza)
assert FK.DECISIONS[(d1, 1)]["title"] == "Pizza" and dc2["ersetzt"] == "Spaghetti Bolognese"
T.action_undo(dc2["log_id"]); assert FK.DECISIONS[(d1, 1)]["title"] == "Spaghetti Bolognese"
T.action_undo(dc["log_id"]); assert (d1, 1) not in FK.DECISIONS
cl = T.family_decide("nc", d1, "Abendessen", title="Reste")
un = T.family_decide("nc", d1, 1, clear=True); assert (d1, 1) not in FK.DECISIONS
T.action_undo(un["log_id"]); assert FK.DECISIONS[(d1, 1)]["title"] == "Reste"
FK.DECISIONS.clear()
ld = T.family_decide_leaders("nc", week=d1)
assert ld["anzahl"] == 2 and {(x["datum"], x["gericht"]) for x in ld["festlegungen"]} == {(d1, "Pizza"), (d2, "Pfannkuchen")}
T.action_undo(ld["log_id"]); assert not FK.DECISIONS
T.family_decide("nc", d2, "Abendessen", recipe_id="86")
hist = T.family_history("nc", weeks=3)
assert hist["gerichte"] == [] or all(g["datum"] < d1 for g in hist["gerichte"])                 # Rückblick: nur bisherige Wochen
st = T.family_settings("nc", vote_weekday="Donnerstag", vote_time="17:30", shopping_weekday="keiner", shopping_deadline=f"{d3}T10:00")
assert FK.FAM["voteDeadline"] == {"weekday": 4, "time": "17:30"} and FK.FAM["shoppingDay"] is None and FK.FAM["shoppingDeadline"] == f"{d3}T10:00"
T.action_undo(st["log_id"])
assert FK.FAM["voteDeadline"] == {"weekday": 5, "time": "18:00"} and FK.FAM["shoppingDay"]["weekday"] == 6 and FK.FAM["shoppingDeadline"] is None
dp = T.family_delete_proposal("nc", pp["vorschlaege"][1]["id"])
assert "Spaghetti Bolognese" in dp["preview"] and len(FK.PROPOSALS) == 3
T.action_confirm(dp["action_id"]); assert len(FK.PROPOSALS) == 2
# Einkaufsliste
ad = T.family_shopping_add("nc", ["1 l Milch", {"name": "Butter", "quantity": 250, "unit": "g", "note": "irische"}])
assert [a["name"] for a in ad["artikel"]] == ["Milch", "Butter"] and not any(a["zusammengefuehrt"] for a in ad["artikel"])
milk = ad["artikel"][0]["id"]
ad2 = T.family_shopping_add("nc", [{"name": "Milch", "quantity": 0.5, "unit": "l"}])
assert ad2["artikel"][0]["zusammengefuehrt"] and FK.ITEMS[milk]["quantity"] == 1.5 and len(FK.ITEMS) == 2
T.action_undo(ad2["log_id"]); assert FK.ITEMS[milk]["quantity"] == 1.0
upd = T.family_shopping_update("nc", milk, have=1.0)
assert FK.ITEMS[milk]["status"] == "done" and upd["artikel"]["erledigt"]                      # genug da -> abgehakt
T.action_undo(upd["log_id"]); assert FK.ITEMS[milk]["status"] == "open" and FK.ITEMS[milk]["haveQuantity"] is None
sh = T.family_shopping("nc")
assert [a["name"] for a in sh["artikel"]] == ["Milch", "Butter"] and sh["artikel"][1]["kaufen"] == "250 g" and sh["artikel"][1]["notiz"] == "irische"
sy = T.family_shopping_sync("nc", week=d1)
assert sy["neue_vorschlaege"] == 2 and FK.SYNCED[-1] == {"week": pl["woche"]}
sug = T.family_shopping("nc")["vorschlaege_aus_plan"]
assert [s["name"] for s in sug] == ["1 l Milch", "3 Eier"] and sug[0]["aus_plan"] == "Pfannkuchen"
T.family_shopping_suggestions("nc", accept=[{"id": sug[1]["id"], "have": 1}], dismiss=[sug[0]["id"]])
assert FK.ITEMS[sug[1]["id"]]["status"] == "open" and FK.ITEMS[sug[1]["id"]]["haveQuantity"] == 1 and sug[0]["id"] not in FK.ITEMS
T.family_shopping_update("nc", milk, done=True)
rm = T.family_shopping_remove("nc", item_ids=[sug[1]["id"]], clear_done=True)
assert sorted(rm["artikel"]) == ["3 Eier", "Milch"] and [i["name"] for i in FK.ITEMS.values()] == ["Butter"]
T.action_undo(rm["log_id"]); assert sorted(i["name"] for i in FK.ITEMS.values()) == ["3 Eier", "Butter", "Milch"]
for bad in (lambda: T.family_propose("nc", [{"date": d1, "meal": "Frühstück", "title": "x"}]),
            lambda: T.family_propose("nc", [{"date": "morgen", "meal": 1, "title": "x"}]),
            lambda: T.family_propose("nc", [{"date": d1, "meal": 1}]), lambda: T.family_vote("nc", pizza, member="Oma"),
            lambda: T.family_vote("nc", 99999), lambda: T.family_decide("nc", d1, 1),
            lambda: T.family_settings("nc", vote_time="25:00"), lambda: T.family_settings("nc", vote_weekday="Funtag"),
            lambda: T.family_shopping_update("nc", 99999, done=True), lambda: T.family_shopping_remove("nc", item_ids=[99999]),
            lambda: T.family_propose("nurlesen", [{"date": d1, "meal": 1, "title": "x"}]), lambda: T.family_plan("nc", week="nächste")):
    try:
        bad(); raise SystemExit("Familytable-Schutz greift nicht")
    except tools.ToolError:
        pass
FK.FAM["isParent"] = False
try:
    T.family_decide("nc", d1, 1, title="x"); raise SystemExit("Kind durfte festlegen")
except tools.ToolError as e:
    assert "nur Eltern" in str(e)
FK.FAM["isParent"] = True
db.x("UPDATE services SET config=json_set(config,'$.cookbook',json('false'),'$.familytable',json('false')) WHERE name='nc'")
for bad in (lambda: T.cookbook_recipes("nc"), lambda: T.family_overview("nc")):
    try:
        bad(); raise SystemExit("App-Schalter greift nicht")
    except tools.ToolError as e:
        assert "nicht eingeschaltet" in str(e)
from hub import web
assert web.run_test("dav", {"preset": "nextcloud", "base_url": "http://127.0.0.1:8768", "username": "u", "caldav_url": "", "carddav_url": "",
                            "cookbook": True, "familytable": True}, "geheim").endswith("Kochbuch: 2 Rezepte, Familytable: Familie Muster (Elternteil)"), \
    web.run_test("dav", {"preset": "nextcloud", "base_url": "http://127.0.0.1:8768", "username": "u", "caldav_url": "", "carddav_url": "", "cookbook": True, "familytable": True}, "geheim")

# ---------- WordPress-Blog gegen Test-Server ----------
import base64 as _b64
import fake_blog as FB
from hub import newsletter
FB.start(8770)
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,1,1,1,?)",
     ("blog", "Blog", "wordpress", json.dumps({"username": "claude", "base_url": "http://127.0.0.1:8770"}), crypto.enc("abcd efgh ijkl mnop"), time.time()))
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,0,0,0,?)",
     ("bloglesen", "Blog lesen", "wordpress", json.dumps({"username": "claude", "base_url": "http://127.0.0.1:8770"}), crypto.enc("abcd efgh ijkl mnop"), time.time()))
bp = T.blog_posts("blog")
assert [x["titel"] for x in bp["beitraege"]] == ["Mein Entwurf", "Hallo Welt"] and bp["beitraege"][0]["status"] == "Entwurf", bp
assert [x["titel"] for x in T.blog_posts("blog", status="publish")["beitraege"]] == ["Hallo Welt"]
assert [x["titel"] for x in T.blog_posts("blog", category="schule & it")["beitraege"]] == []
tm = T.blog_terms("blog")
assert {"id": 4, "name": "Schule & IT", "beitraege": 1} in tm["kategorien"] and tm["schlagwoerter"][0]["name"] == "Python"
one = T.blog_post("blog", 11)
assert one["quelltext"] and one["text"] == "<p>Text</p>" and one["kategorien"] == ["Allgemein"] and one["schlagwoerter"] == ["Python"]
pub = T.blog_post("blog", 10)                                                     # fremder Beitrag: nur lesbarer Text
assert not pub["quelltext"] and pub["text"] == "Erster Beitrag."
cd = T.blog_create_draft("blog", "Jupyter im Unterricht", "## Warum\n\nWeil es **geht**.\n\n- eins\n- zwei",
                         categories=["Schule & IT", 1], tags=["python"], excerpt="Kurz")
nd = FB.POSTS[cd["id"]]
assert nd["status"] == "draft" and nd["categories"] == [4, 1] and nd["tags"] == [9] and nd["excerpt"] == "Kurz"
assert "<!-- wp:heading -->" in nd["content"] and "<strong>geht</strong>" in nd["content"] and "<!-- wp:list -->" in nd["content"]
assert cd["vorschau"].endswith(f"?p={cd['id']}&preview=true")
try:
    T.blog_create_draft("blog", "x", "y", categories=["Neu"]); raise SystemExit("Unbekannte Kategorie angelegt")
except tools.ToolError as e:
    assert "gibt es nicht: Neu" in str(e) and "Allgemein" in str(e), e
ud = T.blog_update_draft("blog", cd["id"], title="Jupyter im Unterricht (Entwurf 2)", content="<p>roh</p>", format="html", tags=[])
assert nd["title"].endswith("(Entwurf 2)") and nd["content"] == "<p>roh</p>" and nd["tags"] == [] and ud["geaendert"] == ["Titel", "Text", "Schlagwörter"]
T.action_undo(ud["log_id"]); assert nd["title"] == "Jupyter im Unterricht" and nd["tags"] == [9] and "wp:heading" in nd["content"]
assert T.blog_update_draft("blog", cd["id"], excerpt="Kurz")["status"] == "unverändert"
for bad in (lambda: T.blog_update_draft("blog", 10, title="x"), lambda: T.blog_create_draft("bloglesen", "x", "y"),
            lambda: T.blog_publish("bloglesen", cd["id"]), lambda: T.blog_trash_post("bloglesen", cd["id"]),
            lambda: T.blog_post("blog", 999), lambda: T.blog_publish("blog", 10), lambda: T.blog_publish("blog", cd["id"], date="morgen"),
            lambda: T.blog_create_draft("blog", "x", "y", format="docx"), lambda: T.blog_posts("cloud")):
    try:
        bad(); raise SystemExit("Blog-Schutz greift nicht")
    except tools.ToolError:
        pass
# Bilder: aus der Nextcloud, als base64, nie Nicht-Bilder; Rückgängig löscht wirklich
fake_deck.FILES["/Bilder/tafel.png"] = b"\x89PNG fake"
um = T.blog_upload_media("blog", "Tafelbild mit Klassendiagramm", cloud_service="nc", path="Bilder/tafel.png", caption="Stunde 3")
assert FB.MEDIA[um["id"]]["alt_text"] == "Tafelbild mit Klassendiagramm" and FB.MEDIA[um["id"]]["type"] == "image/png" and um["markdown"].startswith("![Tafelbild")
T.action_undo(um["log_id"]); assert um["id"] not in FB.MEDIA
u2 = T.blog_upload_media("blog", "Logo", filename="logo.webp", data_base64=_b64.b64encode(b"RIFFxxxxWEBP").decode())
assert FB.MEDIA[u2["id"]]["type"] == "image/webp"
for bad in (lambda: T.blog_upload_media("blog", "x", cloud_service="nc", path="notiz.txt"),
            lambda: T.blog_upload_media("blog", " ", filename="a.png", data_base64="aGk="),
            lambda: T.blog_upload_media("blog", "x", filename="a.png", data_base64="kein base64!")):
    try:
        bad(); raise SystemExit("Upload-Schutz greift nicht")
    except tools.ToolError:
        pass
# Veröffentlichen und Papierkorb nur nach Freigabe
pb = T.blog_publish("blog", cd["id"], date="2026-12-24T09:00")
assert "PLANEN für 2026-12-24 09:00" in pb["preview"] and "Schule & IT" in pb["preview"] and nd["status"] == "draft"
rp = T.action_confirm(pb["action_id"]); assert nd["status"] == "future" and nd["date"] == "2026-12-24T09:00:00" and rp["status"] == "geplant"
pb = T.blog_publish("blog", cd["id"]); assert "VERÖFFENTLICHEN" in pb["preview"]
T.action_confirm(pb["action_id"]); assert nd["status"] == "publish"
tp = T.blog_trash_post("blog", 11); assert "Mein Entwurf" in tp["preview"] and FB.POSTS[11]["status"] == "draft"
T.action_confirm(tp["action_id"]); assert FB.POSTS[11]["status"] == "trash"
cd2 = T.blog_create_draft("blog", "Wegwerf", "Text")
T.action_undo(cd2["log_id"]); assert FB.POSTS[cd2["id"]]["status"] == "trash"
# Verbindungstest: falsches Passwort und Admin-Konto
from hub import web as _web
assert _web.run_test("wordpress", {"base_url": "http://127.0.0.1:8770", "username": "claude"}, "abcdefghijklmnop").startswith("Verbindung ok: angemeldet als claude (Rolle author)")
for pw_, user_, text_ in (("falsch", "claude", "Anmeldung abgelehnt"), ("admin pass word 1234", "chef", "Website verwalten")):
    try:
        _web.run_test("wordpress", {"base_url": "http://127.0.0.1:8770", "username": user_}, pw_); raise SystemExit("Verbindungstest ließ durch")
    except (ValueError, Exception) as e:
        assert text_ in str(e), e
cfgw, _ = _web.read_service_form({"base_url": "https://blog.example.de/wp-admin/", "username": "claude", "p_read": "1"}, "wordpress")
assert cfgw["base_url"] == "https://blog.example.de" and cfgw["site_admin"] is False
try:
    _web.run_test("wordpress", {"base_url": "http://127.0.0.1:8770", "username": "claude", "site_admin": True}, "abcdefghijklmnop"); raise SystemExit("Autor als Website-Admin")
except ValueError as e:
    assert "Rolle Administrator" in str(e)
assert _web.run_test("wordpress", {"base_url": "http://127.0.0.1:8770", "username": "chef", "site_admin": True}, "admin pass word 1234").startswith("Verbindung ok")
# Seiten lesen geht auch als Autor; Website-Verwaltung nur mit Häkchen
assert [x["titel"] for x in T.blog_posts("blog", type="pages", status="publish")["seiten"]] == ["Impressum"]
assert T.blog_post("blog", 20, type="pages")["text"] == "Max Muster"
try:
    T.blog_site("blog"); raise SystemExit("Website-Verwaltung ohne Häkchen")
except tools.ToolError as e:
    assert "nicht eingeschaltet" in str(e)
FB.ADMIN[0] = True
db.x("UPDATE services SET config=json_set(config,'$.site_admin',json('true')) WHERE name='blog'")
site = T.blog_site("blog")
assert site["einstellungen"]["Titel der Website"] == "Muster-Blog" and site["theme"]["block_theme"] and site["menu_positionen"] == {"primary": 3}
assert site["anzahl"]["kommentare_wartend"] == 1
# Seite live ändern: Vorschau, dann Rückgängig
pl = T.blog_update_live("blog", 20, type="pages", content="Max Muster\n\nMusterweg 1", menu_order=1)
assert "SEITE LIVE ÄNDERN" in pl["preview"] and "Musterweg 1" in pl["preview"] and "Reihenfolge: 2 -> 1" in pl["preview"]
assert "Musterweg" not in FB.POSTS[20]["content"]
rl = T.action_confirm(pl["action_id"]); assert "Musterweg 1" in FB.POSTS[20]["content"] and FB.POSTS[20]["menu_order"] == 1 and rl["rueckgaengig_moeglich"]
T.action_undo(rl["log_id"]); assert FB.POSTS[20]["content"].startswith("<!-- wp:paragraph -->\n<p>Max Muster") and FB.POSTS[20]["menu_order"] == 2
nd2 = T.blog_create_draft("blog", "Kontakt", "Schreib mir.", type="pages", parent=20)
assert FB.POSTS[nd2["id"]]["type"] == "page" and FB.POSTS[nd2["id"]]["parent"] == 20 and "page_id=" in nd2["vorschau"]
try:
    T.blog_create_draft("blog", "x", "y", type="pages", categories=["Allgemein"]); raise SystemExit("Seite mit Kategorie")
except tools.ToolError:
    pass
pp2 = T.blog_publish("blog", nd2["id"], type="pages"); T.action_confirm(pp2["action_id"]); assert FB.POSTS[nd2["id"]]["status"] == "publish"
# Einstellungen
se = T.blog_update_settings("blog", {"description": "Notizen aus Schule und Technik", "posts_per_page": 10})
assert "Untertitel: 'Notizen' -> 'Notizen aus Schule und Technik'" in se["preview"] and "Beiträge pro Seite" not in se["preview"]
rs = T.action_confirm(se["action_id"]); assert FB.SETTINGS["description"] == "Notizen aus Schule und Technik"
T.action_undo(rs["log_id"]); assert FB.SETTINGS["description"] == "Notizen"
try:
    T.blog_update_settings("blog", {"admin_email": "x@y.de"}); raise SystemExit("Unbekannte Einstellung durchgelassen")
except tools.ToolError as e:
    assert "Unbekannte Einstellungen" in str(e)
# Menü: hinzufügen, umbenennen, entfernen, alles auf einmal zurück
mn = T.blog_menus("blog")["menues"][0]
assert mn["name"] == "Hauptmenü" and [e["titel"] for e in mn["eintraege"]] == ["Start", "Impressum"]
cm = T.blog_change_menu("blog", 3, add=[{"title": "Kontakt", "page_id": nd2["id"], "position": 3}], update=[{"id": 31, "title": "Startseite"}], remove=[32])
assert "+ Kontakt" in cm["preview"] and "- Impressum" in cm["preview"] and len(FB.ITEMS) == 2
rc = T.action_confirm(cm["action_id"])
assert sorted(i["title"] for i in FB.ITEMS.values()) == ["Kontakt", "Startseite"]
T.action_undo(rc["log_id"])
assert sorted((i["title"], i.get("object_id")) for i in FB.ITEMS.values()) == [("Impressum", 20), ("Start", 0)]
# Vorlage, Stile, Widget, Plugin
assert T.blog_templates("blog", kind="template-parts")["vorlagen"][0]["bereich"] == "footer"
tp_ = T.blog_template("blog", "muster//footer", kind="template-parts")["quelltext"]
try:
    T.blog_update_template("blog", "muster//footer", "<!-- wp:paragraph --><p>kaputt</p>", kind="template-parts"); raise SystemExit("Kaputte Vorlage durchgelassen")
except tools.ToolError as e:
    assert "Blockkommentare" in str(e)
ut = T.blog_update_template("blog", "muster//footer", tp_.replace("© Muster", "© 2026 Muster"), kind="template-parts")
rt = T.action_confirm(ut["action_id"]); assert "2026" in FB.TEMPLATES["muster//footer"]["content"]
T.action_undo(rt["log_id"]); assert FB.TEMPLATES["muster//footer"]["content"] == tp_
us = T.blog_update_styles("blog", styles={"color": {"background": "#fff"}})
rs2 = T.action_confirm(us["action_id"]); assert FB.STYLES[77]["styles"]["color"] == {"text": "#111", "background": "#fff"}       # eingemischt
T.action_undo(rs2["log_id"]); assert FB.STYLES[77]["styles"]["color"] == {"text": "#111"}
assert T.blog_widgets("blog")["bereiche"][0]["widgets"][0]["inhalt"] == "Hallo"
uw = T.blog_update_widget("blog", "block-2", "<!-- wp:paragraph --><p>Servus</p><!-- /wp:paragraph -->")
rw = T.action_confirm(uw["action_id"]); T.action_undo(rw["log_id"]); assert FB.WIDGETS["block-2"]["instance"]["raw"]["content"] == "<p>Hallo</p>"
assert T.blog_plugins("blog")["plugins"][0]["aktiv"] is True
tg = T.blog_toggle_plugin("blog", "Akismet", False); assert "PLUGIN AUSSCHALTEN" in tg["preview"]
rg = T.action_confirm(tg["action_id"]); assert FB.PLUGINS["akismet/akismet"]["status"] == "inactive"
T.action_undo(rg["log_id"]); assert FB.PLUGINS["akismet/akismet"]["status"] == "active"
assert T.blog_toggle_plugin("blog", "akismet/akismet", True)["status"] == "unverändert"
for bad in (lambda: T.blog_toggle_plugin("blog", "hello-dolly", True), lambda: T.blog_change_menu("blog", 3, remove=[999]),
            lambda: T.blog_update_styles("blog"), lambda: T.blog_change_menu("blog", 3)):
    try:
        bad(); raise SystemExit("Website-Schutz greift nicht")
    except tools.ToolError:
        pass
# Kommentare, Begriffe, Medien
ck = T.blog_comments("blog")["kommentare"]
assert ck[0]["von"] == "Leserin" and ck[0]["status"] == "wartet"
mo = T.blog_moderate_comment("blog", 5, "approve"); assert FB.COMMENTS[5]["status"] == "approved"
T.action_undo(mo["log_id"]); assert FB.COMMENTS[5]["status"] == "hold"
rp_ = T.blog_reply_comment("blog", 5, "Danke dir!"); assert "Leserin" in rp_["preview"] and "Danke dir!" in rp_["preview"]
rr = T.action_confirm(rp_["action_id"]); reply = max(FB.COMMENTS); assert FB.COMMENTS[reply]["parent"] == 5
T.action_undo(rr["log_id"]); assert FB.COMMENTS[reply]["status"] == "trash"
ct = T.blog_create_term("blog", "categories", "Unterricht", parent="Schule & IT")
assert any(t["name"] == "Unterricht" and t["parent"] == 4 for t in FB.CATS)
T.action_undo(ct["log_id"]); assert not any(t["name"] == "Unterricht" for t in FB.CATS)
um2 = T.blog_update_media("blog", u2["id"], alt_text="Logo des Blogs"); assert FB.MEDIA[u2["id"]]["alt_text"] == "Logo des Blogs"
T.action_undo(um2["log_id"]); assert FB.MEDIA[u2["id"]]["alt_text"] == "Logo"
assert T.blog_media("blog")["medien"][0]["alt"] == "Logo"
db.x("UPDATE services SET p_send=0 WHERE name='blog'")
try:
    T.blog_update_settings("blog", {"title": "X"}); raise SystemExit("Live-Änderung ohne Recht")
except tools.ToolError:
    pass
db.x("UPDATE services SET p_send=1 WHERE name='blog'")
FB.ADMIN[0] = False

# ---------- Newsletter (MailPoet) ----------
nl_ = T.newsletter_list("blog")
assert [x["id"] for x in nl_["newsletter"]] == [4, 2] and nl_["newsletter"][0]["termin"] == "2099-12-29 06:30" and nl_["listen"][0] == {"id": 3, "name": "Newsletter", "abonnenten": 12}, nl_
nd_ = T.newsletter_create_draft("blog", "Nr. 5", "Hallo **du**,\n\n## Neu\n\n[a_b_c](https://example.org/x_y_z)\n\n[Button: Lesen](https://example.org/)\n\n---\n\n```\nPrompt <x>\n```")
nb_ = FB.NEWS[nd_["id"]]["body"]
assert nd_["gestaltung_aus"] == "Nr. 1 (2)" and FB.NEWS[nd_["id"]]["lists"] == [3] and FB.NEWS[nd_["id"]]["status"] == "draft", nd_
types_ = [x["type"] for x in newsletter.leaves(nb_["content"])]
assert types_ == ["spacer", "text", "divider", "text", "button", "divider", "text", "spacer", "footer"], types_
nt_ = T.newsletter_read("blog", nd_["id"])["text"]
assert "> muster" in nt_ and "Impressum" in nt_ and "Alter Text" not in nt_ and "Prompt <x>" in nt_ and "https://example.org/x_y_z" in nt_, nt_
assert "#0097a7" in json.dumps(nb_["content"]) and "Alter Text" in json.dumps(FB.NEWS[2])      # Akzentfarbe übernommen, Vorlage unberührt
nu_ = T.newsletter_update_draft("blog", nd_["id"], subject="Nr. 5b", content="Ganz neu")
assert "Ganz neu" in json.dumps(FB.NEWS[nd_["id"]]["body"]) and "Prompt" not in json.dumps(FB.NEWS[nd_["id"]]["body"]) and "muster" in json.dumps(FB.NEWS[nd_["id"]]["body"])
T.action_undo(nu_["log_id"]); assert FB.NEWS[nd_["id"]]["body"] == nb_ and FB.NEWS[nd_["id"]]["subject"] == "Nr. 5"
ns_ = T.newsletter_schedule("blog", nd_["id"], "2099-12-28T10:00")
assert "12 Abonnenten" in ns_["preview"] and "Montag, 28.12.2099 10:00" in ns_["preview"] and FB.NEWS[nd_["id"]]["status"] == "draft", ns_
T.newsletter_update_draft("blog", nd_["id"], preheader="Neu dabei")
for bad in (lambda: T.action_confirm(ns_["action_id"]), lambda: T.newsletter_schedule("blog", nd_["id"], "2020-01-01T10:00"),
            lambda: T.newsletter_schedule("blog", nd_["id"], "2099-02-31T10:00"), lambda: T.newsletter_schedule("blog", 4, "2099-12-28T10:00"),
            lambda: T.newsletter_update_draft("blog", 4, subject="x"), lambda: T.newsletter_unschedule("blog", 2), lambda: T.newsletter_read("blog", 999),
            lambda: T.newsletter_create_draft("blog", "x", "y", design_from=4), lambda: T.newsletter_create_draft("bloglesen", "x", "y"),
            lambda: T.newsletter_schedule("bloglesen", nd_["id"], "2099-12-28T10:00"), lambda: T.newsletter_unschedule("bloglesen", 4)):
    try:
        bad(); raise SystemExit("Newsletter-Schutz greift nicht")
    except (tools.ToolError, actions.ActionError):
        pass
ns_ = T.newsletter_schedule("blog", nd_["id"], "2099-12-28T10:00")
assert T.action_confirm(ns_["action_id"])["termin"] == "2099-12-28 10:00" and FB.NEWS[nd_["id"]]["status"] == "scheduled"
nx_ = T.newsletter_unschedule("blog", nd_["id"]); assert FB.NEWS[nd_["id"]]["status"] == "scheduled"
T.action_confirm(nx_["action_id"]); assert FB.NEWS[nd_["id"]]["status"] == "draft"
T.action_undo(nd_["log_id"]); assert FB.NEWS[nd_["id"]]["status"] == "trash" and FB.NEWS[4]["status"] == "scheduled"
assert [x["type"] for x in newsletter.leaves(newsletter.build("Text")["content"])] == ["spacer", "text", "spacer", "footer"]
FB.NEWS_PLUGIN[0] = False
try:
    T.newsletter_list("blog"); raise SystemExit("Fehlendes Plugin nicht erkannt")
except tools.ToolError as e:
    assert "MCP-Hub für MailPoet" in str(e)

# ---------- osTicket gegen Test-Server ----------
import fake_ost
from hub import osticket as ostmod
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,1,0,1,?)",
     ("support", "Support", "osticket", json.dumps({"username": "api-key", "base_url": "http://127.0.0.1:8768/helpdesk"}), crypto.enc("ostkey"), time.time()))
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,0,0,0,?)",
     ("supportlesen", "Support lesen", "osticket", json.dumps({"username": "api-key", "base_url": "http://127.0.0.1:8768/helpdesk"}), crypto.enc("ostkey"), time.time()))
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,1,0,1,?)",
     ("supportfalsch", "Support falsch", "osticket", json.dumps({"username": "api-key", "base_url": "http://127.0.0.1:8768/helpdesk"}), crypto.enc("nope"), time.time()))
OT = fake_ost.TICKETS
ov = T.osticket_overview("support")
assert ostmod._PREFIX["http://127.0.0.1:8768/helpdesk"] == "/api/http.php"            # Ausweichweg gefunden und gemerkt
assert ov["agent"] == "Mia Beispiel" and [x["nummer"] for x in ov["meine_offenen"]] == ["100101"], ov
assert [x["nummer"] for x in ov["nicht_zugewiesen"]] == ["100102"] and [x["nummer"] for x in ov["ueberfaellig"]] == ["100102"]
assert ov["meine_offenen"][0]["geaendert"] == "2026-11-25 07:10" and ov["meine_offenen"][0]["von"] == "Sabine Kurz <s.kurz@example.org>"   # UTC -> Berlin
assert [x["nummer"] for x in T.osticket_tickets("support")["tickets"]] == ["100101", "100102"]
assert [x["nummer"] for x in T.osticket_tickets("support", state="closed")["tickets"]] == ["100103"]
assert [x["nummer"] for x in T.osticket_tickets("support", state="all", query="drucker")["tickets"]] == ["100103"]
assert [x["nummer"] for x in T.osticket_tickets("support", state="all", assigned="5")["tickets"]] == ["100103"]
pg = T.osticket_tickets("support", state="all", limit=1)
assert len(pg["tickets"]) == 1 and pg["weitere"] is True
tk = T.osticket_ticket("support", "#100101")
assert tk["antwort_geht_an"] == ["s.kurz@example.org"] and tk["antwort_kopie_an"] == ["hausmeister@example.org"] and tk["darf"]["antworten"]
assert [e["art"] for e in tk["verlauf"]] == ["nachricht", "notiz"] and tk["verlauf"][0]["anhaenge"][0] == {"id": 77, "name": "foto.txt", "bytes": 12}
assert tk["verlauf"][0]["zeit"] == "2026-11-20 08:30" and tk["status_id"] == 1
assert T.osticket_ticket("support", "100101", max_chars=2000)["gekuerzt"] is False
om = T.osticket_meta("support")
assert [s["name"] for s in om["status"]] == ["Open", "Resolved", "Closed"] and om["agenten"][1]["id"] == 5 and om["ich"] == 2
assert T.osticket_attachment("support", "100101", 77)["text"].strip() == "Bild folgt."
# Antwort: erst Vorschau, nichts gesendet
pr = T.osticket_reply("support", "100101", "Hallo Frau Kurz,\n\nwir tauschen den Beamer am Freitag.", status="geschlossen",
                      cloud_service="nc", cloud_paths=["Dokumente/Vertrag 2026.txt"])
assert "ANTWORT AUF TICKET #100101" in pr["preview"] and "An: s.kurz@example.org" in pr["preview"] and "Kopie: hausmeister@example.org" in pr["preview"]
assert "Status danach: Resolved" in pr["preview"] and "Anhänge: Vertrag 2026.txt" in pr["preview"] and "tauschen den Beamer" in pr["preview"]
assert not fake_ost.MAILS and len(OT["100101"]["thread"]) == 2 and OT["100101"]["status_id"] == 1
rr = T.action_confirm(pr["action_id"])
assert rr["status"] == "gesendet" and rr["ticket_status"] == "Resolved" and rr["rueckgaengig_moeglich"] is False
assert fake_ost.MAILS[-1]["to"] == ["s.kurz@example.org", "hausmeister@example.org"] and fake_ost.MAILS[-1]["signature"] == "mine"
last = OT["100101"]["thread"][-1]
assert last["type"] == "response" and last["attachments"][0]["name"] == "Vertrag 2026.txt" and OT["100101"]["status_id"] == 2
try:
    T.action_confirm(pr["action_id"]); raise SystemExit("Antwort ließ sich zweimal senden")
except tools.ToolError:
    pass
assert len(fake_ost.MAILS) == 1
# Status, Zuweisung, Notiz: sofort, mit Rückgängig
st = T.osticket_set_status("support", "100101", status="offen", comment="Nutzerin meldet sich erneut")
assert OT["100101"]["status_id"] == 1 and st["ticket_status"] == "Open" and OT["100101"]["thread"][-1]["text"] == "Nutzerin meldet sich erneut"
T.action_undo(st["log_id"]); assert OT["100101"]["status_id"] == 2
st = T.osticket_set_status("support", "100101", status_id=3); assert OT["100101"]["status_id"] == 3
asg = T.osticket_assign("support", "100102", me=True)
assert OT["100102"]["assignee_id"] == 2 and asg["zugewiesen"] == "Mia Beispiel"
T.action_undo(asg["log_id"]); assert OT["100102"]["assignee_id"] == 0
asg = T.osticket_assign("support", "100102", agent_id=5); assert OT["100102"]["assignee_id"] == 5
T.osticket_assign("support", "100102", unassign=True); assert OT["100102"]["assignee_id"] == 0
nt = T.osticket_note("support", "100102", "Passwort per Telefon mitgeteilt.", title="Erledigt", status="Resolved")
assert OT["100102"]["thread"][-1]["type"] == "note" and OT["100102"]["status_id"] == 2 and nt["ticket_status"] == "Resolved" and len(fake_ost.MAILS) == 1
ct = T.osticket_create_ticket("support", "neu@example.org", "Nora Neu", "Tablet lädt nicht", "Seit gestern.")
assert ct["ticket"] == "100200" and fake_ost.CREATED[-1]["autorespond"] is False and fake_ost.CREATED[-1]["email"] == "neu@example.org"
assert T.osticket_ticket("support", "100200")["verlauf"][0]["text"] == "Seit gestern."
for bad in (lambda: T.osticket_reply("supportlesen", "100101", "x"), lambda: T.osticket_note("supportlesen", "100101", "x"),
            lambda: T.osticket_set_status("supportlesen", "100101", status="offen"), lambda: T.osticket_ticket("support", "999"),
            lambda: T.osticket_set_status("support", "100101", status="gelöscht"), lambda: T.osticket_assign("support", "100101"),
            lambda: T.osticket_assign("support", "100101", agent_id=99), lambda: T.osticket_reply("support", "100101", "  "),
            lambda: T.osticket_overview("cloud"), lambda: T.wiki_books("support")):
    try:
        bad(); raise SystemExit("osTicket-Schutz greift nicht")
    except tools.ToolError:
        pass
try:
    T.osticket_overview("supportfalsch"); raise SystemExit("falscher Key nicht erkannt")
except tools.ToolError as e:
    assert "IP-Adresse des Hubs" in str(e), e
fake_ost.WRITE[0] = False
try:
    T.osticket_note("support", "100101", "x"); raise SystemExit("Schreibsperre des Plugins nicht gemeldet")
except tools.ToolError as e:
    assert "abgeschaltet" in str(e), e
fake_ost.WRITE[0] = True
# Senderecht entzogen: eine schon vorbereitete Antwort geht nicht mehr raus
pr = T.osticket_reply("support", "100102", "Noch eine Frage?")
db.x("UPDATE services SET p_send=0 WHERE name='support'")
try:
    T.action_confirm(pr["action_id"]); raise SystemExit("Antwort ohne Senderecht")
except tools.ToolError:
    pass
assert len(fake_ost.MAILS) == 1
db.x("UPDATE services SET p_send=1 WHERE name='support'")
from hub import web
assert web.run_test("osticket", {"base_url": "http://127.0.0.1:8768/helpdesk"}, "ostkey").startswith("Verbindung ok: osTicket v1.17.7, Agent Mia Beispiel")
cfgo, _ = web.read_service_form({"base_url": "https://support.example.de/scp/", "p_read": "1"}, "osticket")
assert cfgo["base_url"] == "https://support.example.de" and cfgo["username"] == "api-key"
tl = next(d for d in T.list_services()["dienste"] if d["service"] == "support")
assert tl["art"] == "tickets" and "send" in tl["rechte"]

# ---------- BookStack-Wiki gegen Test-Server ----------
import fake_wiki
fake_wiki.start(8769)
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,1,0,0,?)",
     ("ghbwiki", "GHB Wiki", "bookstack", json.dumps({"username": "tid", "base_url": "http://127.0.0.1:8769"}), crypto.enc("tsecret"), time.time()))
assert T.wiki_books("ghbwiki")["buecher"][0]["titel"] == "GHB A-Z"
toc = T.wiki_book("ghbwiki", 7)["inhalt"]
assert toc[0]["art"] == "kapitel" and toc[0]["seiten"][0]["titel"] == "Vertretungsplan", toc
hit = T.wiki_search("ghbwiki", "lehrerzimmer")["treffer"]
assert hit[0]["titel"] == "Vertretungsplan" and "Treffer zu lehrerzimmer" in hit[0]["auszug"], hit
pg = T.wiki_page("ghbwiki", 1)
assert pg["editor"] == "visuell" and "Vertretungsplan hängt im Lehrerzimmer" in pg["text"], pg
np_ = T.wiki_create_page("ghbwiki", "WLAN", "# WLAN\n\nDas Netz heißt **GHB**.", chapter_id=3)
assert fake_wiki.PAGES[np_["id"]]["chapter_id"] == 3 and np_["url"].endswith("/books/ghb-a-z/page/s%d" % np_["id"])
up = T.wiki_update_page("ghbwiki", np_["id"], append_markdown="Passwort im Sekretariat.")
assert fake_wiki.PAGES[np_["id"]]["markdown"].endswith("**GHB**.\n\nPasswort im Sekretariat.") and up["hinweis"] == ""
T.action_undo(up["log_id"]); assert fake_wiki.PAGES[np_["id"]]["markdown"] == "# WLAN\n\nDas Netz heißt **GHB**."
uv = T.wiki_update_page("ghbwiki", 1, markdown="Neu geschrieben.")
assert "Markdown-Seite" in uv["hinweis"] and fake_wiki.PAGES[1]["markdown"] == "Neu geschrieben."
T.action_undo(uv["log_id"]); assert fake_wiki.PAGES[1]["markdown"] == "" and "Lehrerzimmer" in fake_wiki.PAGES[1]["html"]
assert T.wiki_create_chapter("ghbwiki", 7, "W")["titel"] == "W"
wd = T.wiki_delete_page("ghbwiki", np_["id"])
assert "WLAN" in wd["preview"] and np_["id"] in fake_wiki.PAGES
T.action_confirm(wd["action_id"]); assert np_["id"] not in fake_wiki.PAGES
n2 = T.wiki_create_page("ghbwiki", "Kurz", "x", book_id=7); T.action_undo(n2["log_id"]); assert n2["id"] not in fake_wiki.PAGES
db.x("UPDATE services SET secret=? WHERE name='ghbwiki'", (crypto.enc("falsch"),))
for bad in (lambda: T.wiki_books("ghbwiki"), lambda: T.wiki_books("cloud"), lambda: T.calendar_list("ghbwiki")):
    try:
        bad(); raise SystemExit("Wiki-Schutz greift nicht")
    except tools.ToolError:
        pass
assert [d for d in T.list_services()["dienste"] if d["service"] == "ghbwiki"][0]["art"] == "wiki"
db.x("DELETE FROM services WHERE name='ghbwiki'")

# ---------- GitLab gegen Test-Server ----------
import fake_gitlab as FG
from hub import gitlab as _gl
FG.start(8771)
GLB = "http://127.0.0.1:8771"
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,1,0,0,?)",
     ("gitlab", "GitLab Muster", "gitlab", json.dumps({"username": "token", "base_url": GLB, "login": "claude-hub"}), crypto.enc(FG.TOKEN), time.time()))
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,1,0,0,0,?)",
     ("gitlesen", "GitLab lesen", "gitlab", json.dumps({"username": "token", "base_url": GLB}), crypto.enc(FG.TOKEN), time.time()))
ls_ = [d for d in T.list_services()["dienste"] if d["service"] == "gitlab"][0]
assert ls_["art"] == "gitlab" and ls_["rechte"] == ["read", "organize"] and ls_["benutzer"] == "claude-hub", ls_
# Sichtbar: nur Mitgliedschaften, keine archivierten, zuletzt aktive zuerst
gp = T.gitlab_projects("gitlab")["projekte"]
assert [x["pfad"] for x in gp] == ["holger/knipskarte", "holger/nextcook"] and gp[0]["offene_issues"] == 6, gp
assert gp[0]["letzte_aktivitaet"] == "2026-12-19T22:14:03+01:00"
assert [x["pfad"] for x in T.gitlab_projects("gitlab", suche="cook")["projekte"]] == ["holger/nextcook"]
for bad in ("holger/alt", "holger/geheim", 15, "fremd/projekt"):
    try:
        T.gitlab_create_issue("gitlab", bad, "x"); raise SystemExit("Projekt außerhalb der Sichtbarkeit angenommen")
    except tools.ToolError as e:
        assert "nicht sichtbar" in str(e), e
# Meilensteine mit Zählung aus issues_statistics
ms_ = T.gitlab_milestones("gitlab", "holger/knipskarte")["meilensteine"]
assert [(m["titel"], m["issues_gesamt"], m["issues_erledigt"]) for m in ms_] == [("Beta im TestFlight", 5, 2), ("Release", 1, 0)], ms_
assert ms_[0]["url"].endswith("/-/milestones/2") and ms_[0]["status"] == "aktiv"
assert [m["titel"] for m in T.gitlab_milestones("gitlab", 12, status="alle")["meilensteine"]] == ["Prototyp", "Beta im TestFlight", "Release"]
# Issues: Filter, Paginierung über x-next-page, Labels nur vorhandene
assert len(T.gitlab_issues("gitlab", "holger/knipskarte", status="alle", limit=500)["issues"]) == 20
assert sorted(i["iid"] for i in T.gitlab_issues("gitlab", "holger/knipskarte", meilenstein_id="keiner")["issues"]) == [46, 47]
assert sorted(i["iid"] for i in T.gitlab_issues("gitlab", "holger/knipskarte", meilenstein_id=5, labels=["Feature"])["issues"]) == [40, 42]
assert [i["iid"] for i in T.gitlab_issues("gitlab", "holger/knipskarte", suche="apple")["issues"]] == [42]
try:
    T.gitlab_issues("gitlab", "holger/knipskarte", labels=["gibtsnicht"]); raise SystemExit("Unbekanntes Label durchgelassen")
except tools.ToolError as e:
    assert "Vorhanden: bug, feature" in str(e), e
gi = T.gitlab_issue("gitlab", "holger/knipskarte", 42)
assert gi["beschreibung"] == "Text 42" and [k["text"] for k in gi["kommentare"]] == ["Bitte mit Sign in with Apple"] and gi["meilenstein"] == "Beta im TestFlight"
assert [l["name"] for l in T.gitlab_labels("gitlab", 12)["labels"]] == ["feature", "bug"]
# Überblick fürs Cockpit: genau das Schema der Spezifikation
FG.RATE_LIMIT_ONCE[0] = True                                                     # 429 wird einmal wiederholt
ov = T.gitlab_overview("gitlab", issues_je_meilenstein=2)
assert FG.HITS["429"] == 1 and ov["fehler"] == [] and set(ov) == {"stand", "projekte", "fehler"}
k = ov["projekte"][0]
assert set(k) == {"id", "pfad", "name", "url", "letzte_aktivitaet", "offene_issues", "ohne_meilenstein", "meilensteine"}
assert (k["pfad"], k["offene_issues"], k["ohne_meilenstein"]) == ("holger/knipskarte", 6, 2) and ov["projekte"][1]["meilensteine"] == []
b_ = k["meilensteine"][0]
assert set(b_) == {"id", "iid", "titel", "beschreibung", "start", "faellig", "url", "issues_gesamt", "issues_erledigt", "offene"}
assert (b_["titel"], b_["issues_gesamt"], b_["issues_erledigt"]) == ("Beta im TestFlight", 5, 2) and k["meilensteine"][1]["faellig"] is None
assert [o["iid"] for o in b_["offene"]] == [40, 41] and set(b_["offene"][0]) == {"iid", "titel", "labels", "faellig", "url"}   # fällig zuerst, dann iid
hits = FG.HITS["statistics"]
T.gitlab_overview("gitlab", issues_je_meilenstein=2); assert FG.HITS["statistics"] == hits                    # 60 s Zwischenspeicher
assert [x["pfad"] for x in T.gitlab_overview("gitlab", projekte=["holger/nextcook"])["projekte"]] == ["holger/nextcook"]
FG.FAIL.add(13); _gl.forget((1, "gitlab"))
ovf = T.gitlab_overview("gitlab")
assert [x["pfad"] for x in ovf["projekte"]] == ["holger/knipskarte"] and ovf["fehler"][0]["pfad"] == "holger/nextcook" and "upstream_error" in ovf["fehler"][0]["meldung"]
FG.FAIL.clear()
# Meilenstein anlegen, ändern, schließen, öffnen; Rückgängig
cm = T.gitlab_create_milestone("gitlab", "holger/knipskarte", "Public Release", "Store", faellig="2027-03-01")
assert cm["titel"] == "Public Release" and cm["faellig"] == "2027-03-01" and cm["url"].startswith("https://git.example.de/holger/knipskarte/-/milestones/")
assert "Public Release" in [m["titel"] for m in T.gitlab_overview("gitlab", issues_je_meilenstein=2)["projekte"][0]["meilensteine"]]  # Cache sofort geleert
um = T.gitlab_update_milestone("gitlab", 12, cm["id"], titel="Release 1.0", faellig="", aktion="schliessen")
assert FG.MILESTONES[cm["id"]]["title"] == "Release 1.0" and FG.MILESTONES[cm["id"]]["due_date"] is None and FG.MILESTONES[cm["id"]]["state"] == "closed"
T.action_undo(um["log_id"])
assert FG.MILESTONES[cm["id"]]["title"] == "Public Release" and FG.MILESTONES[cm["id"]]["due_date"] == "2027-03-01" and FG.MILESTONES[cm["id"]]["state"] == "active"
assert T.gitlab_update_milestone("gitlab", 12, cm["id"], titel="Public Release")["hinweis"] == "unverändert"
T.action_undo(cm["log_id"]); assert FG.MILESTONES[cm["id"]]["state"] == "closed" and cm["id"] in FG.MILESTONES    # schließt, löscht nicht
for bad in (lambda: T.gitlab_create_milestone("gitlab", 12, "x", faellig="1.3.2027"), lambda: T.gitlab_update_milestone("gitlab", 12, 999, titel="x"),
            lambda: T.gitlab_update_milestone("gitlab", 13, 5, titel="x")):
    try:
        bad(); raise SystemExit("Meilenstein-Schutz greift nicht")
    except tools.ToolError:
        pass
# Issue: anlegen, zuordnen, Label, kommentieren, schließen, öffnen
ci = T.gitlab_create_issue("gitlab", "holger/knipskarte", "Push-Mitteilungen", "Beschreibung", meilenstein_id=5, labels=["feature"],
                           faellig="2027-01-05", zuweisen="holger")
x_ = FG.ISSUES[(12, ci["iid"])]
assert ci["iid"] == 60 and x_["milestone"] == 5 and x_["labels"] == ["feature"] and ci["zugewiesen"] == ["holger"] and ci["url"].endswith("/-/issues/60")
assert T.gitlab_overview("gitlab", issues_je_meilenstein=2)["projekte"][0]["meilensteine"][0]["offene"][0]["iid"] == 60    # sofort sichtbar
up_ = T.gitlab_update_issue("gitlab", 12, 60, labels_hinzu=["bug"], labels_weg=["feature"], meilenstein_id="keiner", faellig="", zuweisen="",
                            aktion="schliessen")
assert x_["labels"] == ["bug"] and x_["milestone"] is None and x_["due_date"] is None and x_["assignees"] == [] and x_["state"] == "closed"
T.action_undo(up_["log_id"])
assert x_["labels"] == ["feature"] and x_["milestone"] == 5 and x_["due_date"] == "2027-01-05" and [a["username"] for a in x_["assignees"]] == ["holger"] and x_["state"] == "opened"
up2 = T.gitlab_update_issue("gitlab", 12, 60, aktion="schliessen"); T.gitlab_update_issue("gitlab", 12, 60, aktion="oeffnen")
assert x_["state"] == "opened" and T.gitlab_update_issue("gitlab", 12, 60, aktion="oeffnen")["hinweis"] == "unverändert"
cc = T.gitlab_comment_issue("gitlab", "holger/knipskarte", 60, "Erledigt in Build 12")
assert cc["autor"] == "claude-hub" and "#note_" in cc["url"] and "log_id" not in cc
assert T.gitlab_issue("gitlab", 12, 60)["kommentare"][-1]["text"] == "Erledigt in Build 12"
T.action_undo(ci["log_id"]); assert x_["state"] == "closed" and (12, 60) in FG.ISSUES
cl = T.gitlab_create_label("gitlab", 12, "ux", "#00aa88", "Oberfläche"); assert cl["name"] == "ux" and "log_id" not in cl
for bad in (lambda: T.gitlab_create_label("gitlab", 12, "UX"), lambda: T.gitlab_create_label("gitlab", 12, "neu", "grün"),
            lambda: T.gitlab_create_issue("gitlab", 12, "x", labels=["gibtsnicht"]), lambda: T.gitlab_create_issue("gitlab", 12, "x", zuweisen="niemand"),
            lambda: T.gitlab_update_issue("gitlab", 12, 999, titel="x"), lambda: T.gitlab_create_issue("gitlab", 12, "x", meilenstein_id=999),
            lambda: T.gitlab_create_issue("gitlab", 13, "x", meilenstein_id=5)):
    try:
        bad(); raise SystemExit("Issue-Schutz greift nicht")
    except tools.ToolError:
        pass
assert not any(i["title"] == "x" for i in FG.ISSUES.values())
# Rechte und Fehlermeldungen
for bad in (lambda: T.gitlab_create_issue("gitlesen", 12, "x"), lambda: T.gitlab_comment_issue("gitlesen", 12, 42, "x"),
            lambda: T.gitlab_projects("blog")):
    try:
        bad(); raise SystemExit("GitLab-Rechte greifen nicht")
    except tools.ToolError:
        pass
db.x("UPDATE services SET secret=? WHERE name='gitlesen'", (crypto.enc("falsch"),))
try:
    T.gitlab_projects("gitlesen"); raise SystemExit("Falscher Token angenommen")
except tools.ToolError as e:
    assert "GitLab-Token ungültig oder ohne Recht" in str(e) and "falsch" not in str(e)
assert not any(n.startswith("gitlab_") and ("delete" in n or "remove" in n) for n in dir(T))
# Kein Token in Protokoll oder Antworten
assert not db.one("SELECT 1 FROM audit WHERE summary LIKE ?", ("%" + FG.TOKEN + "%",))
# Verbindungstest in der Weboberfläche
from hub import web as _webg
assert _webg.run_test("gitlab", (cg := {"base_url": GLB, "username": "token"}), FG.TOKEN) == \
    "Verbindung ok: angemeldet als claude-hub, 2 Projekte sichtbar, Token läuft ab am 2027-12-20" and cg["login"] == "claude-hub"
for tok_, text_ in ((FG.ADMIN_TOKEN, "Admin"), (FG.READ_TOKEN, "Scope 'api'"), ("falsch", "Token ungültig")):
    try:
        _webg.run_test("gitlab", {"base_url": GLB, "username": "token"}, tok_); raise SystemExit("GitLab-Verbindungstest ließ durch")
    except (ValueError, _gl.GitLabError) as e:
        assert text_ in str(e), e
cfgg, permg = _webg.read_service_form({"base_url": "https://git.example.de/api/v4/", "p_read": "1", "p_organize": "1"}, "gitlab")
assert cfgg["base_url"] == "https://git.example.de" and permg == {"read": 1, "organize": 1, "draft": 0, "send": 0}
db.x("DELETE FROM services WHERE name IN ('gitlab','gitlesen')")
print("Kalender, Kontakte, Deck, Dateien, School Planner, NextLedger, Kochbuch, Familytable, Blog, GitLab, osTicket, Wiki, Freigabe, Rückgängig, Rechte: ok")

# ---------- Mail-Werkzeuge gegen Test-IMAP-Server ----------
import fake_imap
os.environ["HUB_TEST_PLAINTEXT"] = "1"
fake_imap.start(8767)
for n, fl in (("INBOX", ""), ("Entw&APw-rfe", "\\Drafts"), ("Papierkorb", "\\Trash"), ("Rechnungen 2026", ""), ("Gesendet", "\\Sent")):
    fake_imap.box(n, fl)
def raw(frm, subj, body):
    m = mail.EmailMessage(); m["From"] = frm; m["To"] = "mia@example.org"; m["Subject"] = subj
    m["Message-ID"] = f"<{abs(hash(subj))}@x>"; m["Date"] = "Wed, 18 Nov 2026 10:00:00 +0100"; m.set_content(body)
    return m.as_bytes(policy=mail.email.policy.SMTP)
fake_imap.add("INBOX", raw("Jürgen Müller <jm@example.org>", "Rechnung März", "Anbei die Rechnung über 40 €."))
fake_imap.add("INBOX", raw("news@example.com", "Newsletter", "Angebote"), ["\\Seen"])
fake_imap.add("INBOX", raw("amt@example.org", "Rechnung Gebühren", "Bitte zahlen."))
db.x("INSERT INTO services(user_id,name,label,kind,config,secret,p_read,p_organize,p_draft,p_send,created) VALUES(1,?,?,?,?,?,?,?,?,?,?)",
     ("firma", "Firma", "mail", json.dumps({"username": "mia", "imap_host": "127.0.0.1", "imap_port": 8767, "imap_security": "none",
      "from_address": "mia@example.org", "from_name": "Mia"}), crypto.enc("pass wort"), 1, 1, 1, 0, time.time()))
names = [f["name"] for f in T.mail_folders("firma")["ordner"]]
assert "Entwürfe" in names and "Rechnungen 2026" in names, names
r = T.mail_search("firma", subject="Rechnung")
assert r["matches"] == 2 and r["messages"][0]["uid"] == 3 and r["messages"][1]["from"].startswith("Jürgen Müller"), r
assert T.mail_search("firma", sender="Müller")["matches"] == 1                 # Umlaut als Literal
assert T.mail_search("firma", subject="Rechnung", text="Gebühren")["matches"] == 1
assert T.mail_search("firma", unseen=False)["messages"][0]["subject"] == "Newsletter"
m = T.mail_read("firma", "INBOX", 1)
assert "40 €" in m["text"] and m["subject"] == "Rechnung März" and m["flags"] == [], m
r = T.mail_move("firma", "INBOX", [1, 3], "Rechnungen 2026")
assert r["rueckgaengig_moeglich"] and sorted(fake_imap.BOXES["Rechnungen 2026"]["msgs"]) == [1, 2] and list(fake_imap.BOXES["INBOX"]["msgs"]) == [2]
T.action_undo(r["log_id"])
assert sorted(fake_imap.BOXES["INBOX"]["msgs"]) == [2, 4, 5] and not fake_imap.BOXES["Rechnungen 2026"]["msgs"]
T.mail_flag("firma", "INBOX", [4], seen=True, flagged=True)
assert fake_imap.BOXES["INBOX"]["msgs"][4][0] == {"\\Seen", "\\Flagged"}
T.mail_create_folder("firma", "Ablage/Verträge")
assert "Ablage/Vertr&AOQ-ge" in fake_imap.BOXES
p = T.mail_delete("firma", "INBOX", [2])
assert "Newsletter" in p["preview"] and 2 in fake_imap.BOXES["INBOX"]["msgs"]
res = T.action_confirm(p["action_id"])
assert res["ziel"] == "Papierkorb" and len(fake_imap.BOXES["Papierkorb"]["msgs"]) == 1 and 2 not in fake_imap.BOXES["INBOX"]["msgs"]
T.mail_draft("firma", ["jm@example.org"], "Re: Rechnung März", "Danke, ist überwiesen.", reply_folder="INBOX", reply_uid=4, quote_original=True)
d = list(fake_imap.BOXES["Entw&APw-rfe"]["msgs"].values())[0]
dm = mail.email.message_from_bytes(d[1], policy=mail.email.policy.default)
assert dm["In-Reply-To"] and "überwiesen" in dm.get_content() and "> Anbei die Rechnung" in dm.get_content() and "\\Draft" in d[0], dm
try:
    T.mail_send("firma", ["x@example.org"], "x", "y"); raise SystemExit("Senden ohne Recht möglich")
except tools.ToolError as e:
    assert "send" in str(e)
# Anhänge: PDF, Bild, Word, unbekannt
import io, zipfile
from reportlab.pdfgen import canvas
buf = io.BytesIO(); cv = canvas.Canvas(buf); cv.drawString(72, 720, "Rechnung Nr. 4711 Betrag 123,45 EUR"); cv.showPage(); cv.save()
png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
zb = io.BytesIO()
with zipfile.ZipFile(zb, "w") as z:
    z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Erster Absatz</w:t></w:r></w:p><w:p><w:r><w:t>Zweiter</w:t></w:r></w:p></w:body></w:document>")
am = mail.EmailMessage(); am["From"] = "buch@example.org"; am["To"] = "mia@example.org"; am["Subject"] = "Mit Anhang"
am["Message-ID"] = "<att@x>"; am.set_content("Siehe Anhang.")
am.add_attachment(buf.getvalue(), maintype="application", subtype="pdf", filename="Rechnung 4711.pdf")
am.add_attachment(png, maintype="image", subtype="png", filename="foto.png")
am.add_attachment(zb.getvalue(), maintype="application", subtype="vnd.openxmlformats-officedocument.wordprocessingml.document", filename="brief.docx")
am.add_attachment(b"\x00\x01", maintype="application", subtype="octet-stream", filename="daten.bin")
auid = fake_imap.add("INBOX", am.as_bytes(policy=mail.email.policy.SMTP))
info = T.mail_read("firma", "INBOX", auid)
assert [a["name"] for a in info["attachments"]] == ["Rechnung 4711.pdf", "foto.png", "brief.docx", "daten.bin"] and info["attachments"][1]["index"] == 1
pdf = T.mail_attachment("firma", "INBOX", auid, 0)
assert "Rechnung Nr. 4711" in pdf["text"] and "123,45" in pdf["text"], pdf
img = T.mail_attachment("firma", "INBOX", auid, 1)
assert isinstance(img, tools.Image) and img.data == png
assert "Erster Absatz" in T.mail_attachment("firma", "INBOX", auid, 2)["text"]
assert "nicht öffnen" in T.mail_attachment("firma", "INBOX", auid, 3)["hinweis"]
import base64 as _b64
before = set(fake_imap.BOXES["Entw&APw-rfe"]["msgs"])
dr = T.mail_draft("firma", ["x@example.org"], "WG: Mit Anhang", "Zur Info.", attach_from_folder="INBOX", attach_from_uid=auid,
                  files=[{"filename": "notiz.txt", "mime_type": "text/plain", "content_base64": _b64.b64encode("Grüße".encode()).decode()}])
assert dr["anhaenge"] == ["Rechnung 4711.pdf", "foto.png", "brief.docx", "daten.bin", "notiz.txt"], dr
nu = (set(fake_imap.BOXES["Entw&APw-rfe"]["msgs"]) - before).pop()
dm2 = mail.email.message_from_bytes(fake_imap.BOXES["Entw&APw-rfe"]["msgs"][nu][1], policy=mail.email.policy.default)
got = {p.get_filename(): p.get_payload(decode=True) for p in dm2.iter_attachments()}
assert got["Rechnung 4711.pdf"] == buf.getvalue() and got["notiz.txt"].decode() == "Grüße" and len(got) == 5
db.x("UPDATE services SET p_send=1, config=json_set(config,'$.smtp_host','127.0.0.1') WHERE name='firma'")
pv = T.mail_send("firma", ["x@example.org"], "WG", "Text", attach_from_folder="INBOX", attach_from_uid=auid)
assert "Anhänge: Rechnung 4711.pdf, foto.png" in pv["preview"], pv
T.action_cancel(pv["action_id"]); db.x("UPDATE services SET p_send=0 WHERE name='firma'")
# Anhang aus der Nextcloud an einen Entwurf; Mail-Anhang in die Nextcloud legen
before = set(fake_imap.BOXES["Entw&APw-rfe"]["msgs"])
dc = T.mail_draft("firma", ["x@example.org"], "Vertrag", "Anbei.", cloud_service="nc", cloud_paths=["Dokumente/Vertrag 2026.txt"])
assert dc["anhaenge"] == ["Vertrag 2026.txt"], dc
nu = (set(fake_imap.BOXES["Entw&APw-rfe"]["msgs"]) - before).pop()
dm3 = mail.email.message_from_bytes(fake_imap.BOXES["Entw&APw-rfe"]["msgs"][nu][1], policy=mail.email.policy.default)
assert [(p.get_filename(), p.get_payload(decode=True)) for p in dm3.iter_attachments()] == [("Vertrag 2026.txt", b"Vertragstext")]
db.x("UPDATE services SET p_send=1 WHERE name='firma'")
pc = T.mail_send("firma", ["x@example.org"], "Vertrag", "Anbei.", cloud_service="nc", cloud_paths=["notiz.txt"])
assert "Anhänge: notiz.txt" in pc["preview"]; T.action_cancel(pc["action_id"])
db.x("UPDATE services SET p_send=0 WHERE name='firma'")
sv = T.files_save_attachment("nc", "Rechnungen/2026", "firma", "INBOX", auid, 0)
assert sv["pfad"] == "/Rechnungen/2026/Rechnung 4711.pdf" and fake_deck.FILES["/Rechnungen/2026/Rechnung 4711.pdf"] == buf.getvalue()
assert "Rechnung Nr. 4711" in T.files_read("nc", "Rechnungen/2026/Rechnung 4711.pdf")["text"]
T.action_undo(sv["log_id"]); assert "/Rechnungen/2026/Rechnung 4711.pdf" not in fake_deck.FILES
db.x("DELETE FROM services WHERE name='nc'")
del fake_imap.BOXES["INBOX"]["msgs"][auid]
st = T.mail_senders("firma", "INBOX")
assert st["gezaehlt"] == 2 and {x["adresse"] for x in st["top"]} == {"jm@example.org", "amt@example.org"}, st
assert T.mail_search("firma", subject="Rechnung", uids_only=True)["uids"] == [5, 4]
from hub.config import VERSION as _V
assert T.list_services()["hub_version"] == _V
db.x("INSERT INTO pending(id,user_id,ts,kind,service,params,preview,web) VALUES('alt',1,?,?,?,?,?,0)", (time.time() - 4000, "mail_delete", "firma", crypto.enc("{}"), "alt"))
assert "alt" not in [p["action_id"] for p in T.pending_list()["offen"]]
db.x("UPDATE services SET p_send=1, config=json_set(config,'$.smtp_host','127.0.0.1') WHERE name='firma'")
for i in range(10):
    db.audit("mail_send", "firma", "[chat] test")
pp = T.mail_send("firma", ["x@example.org"], "x", "y")
try:
    T.action_confirm(pp["action_id"]); raise SystemExit("Sendegrenze greift nicht")
except tools.ToolError as e:
    assert "Sendegrenze" in str(e), e
db.x("DELETE FROM audit WHERE tool='mail_send'"); db.x("UPDATE services SET p_send=0 WHERE name='firma'")
big = T.mail_move("firma", "INBOX", list(range(1, 80)), "Rechnungen 2026")
assert big["status"] == "wartet_auf_freigabe"
print("Mail: Ordner, Suche, Lesen, Verschieben, Rückgängig, Markieren, Papierkorb, Entwurf: ok")

# ---------- Web + OAuth + MCP über HTTP ----------
db.set_user_field(1, pw_hash=crypto.hash_pw("ein-langes-passwort"))
db.conn().close()
proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "hub.app:app", "--port", "8765", "--log-level", "warning"], cwd=ROOT)
B = "http://localhost:8765"
try:
    for _ in range(50):
        try:
            if requests.get(B + "/healthz", timeout=1).ok: break
        except Exception:
            time.sleep(0.2)
    s = requests.Session()
    csrf = lambda html: re.search(r'name="csrf" value="([^"]+)"', html)[1]
    r = s.get(B + "/"); assert "/login" in r.url
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert s.post(B + "/login", data={"csrf": "falsch", "username": "mia", "password": "x"}).status_code == 400
    assert s.post(B + "/login", data={"csrf": csrf(r.text), "username": "mia", "password": "falsch"}).status_code == 401
    r = s.post(B + "/login", data={"csrf": csrf(s.get(B + "/login").text), "username": "Mia", "password": "ein-langes-passwort"})
    assert r.url.endswith("/totp"), r.url
    sec = re.search(r"<code>([A-Z2-7]+)</code>", r.text)[1]
    r = s.post(B + "/totp", data={"csrf": csrf(r.text), "code": crypto.totp_code(sec, int(time.time()) // 30)})
    assert "Zugriff durch Claude" in r.text and "Cloud" in r.text, r.text[:300]
    assert requests.get(B + "/log", allow_redirects=False).status_code == 303
    assert "Protokoll" in s.get(B + "/log").text and "Nextcloud" in s.get(B + "/services/new?kind=dav&preset=nextcloud").text
    wf = s.get(B + "/services/new?kind=bookstack")
    assert "Token-Secret" in wf.text and "IMAP" not in wf.text and "Entwürfe anlegen" not in wf.text and wf.text.count('name="username"') == 1
    wr = s.post(B + "/services/new?kind=bookstack", data={"csrf": csrf(wf.text), "label": "Wiki", "base_url": "http://unsicher.example", "username": "a", "password": "b", "p_read": "1"})
    assert wr.status_code == 400 and "https://" in wr.text
    r = s.get(B + "/services/new?kind=mail")
    assert r.text.count('name="username"') == 1 and r.text.count('name="password"') == 1 and "Token-ID" not in r.text
    r = s.post(B + "/services/new?kind=mail", data={"csrf": csrf(r.text), "label": "Test", "imap_host": "127.0.0.1", "imap_port": "1", "username": "a", "password": "b", "p_read": "1"})
    assert r.status_code == 400 and "nicht erreichbar" in r.text

    # ohne Token: 401 mit Verweis auf die Metadaten
    r = requests.post(B + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 401 and "resource_metadata" in r.headers["www-authenticate"], (r.status_code, r.headers)
    meta = requests.get(B + "/.well-known/oauth-authorization-server").json()
    assert requests.get(B + "/.well-known/oauth-protected-resource/mcp").json()["authorization_servers"]
    bad = requests.post(meta["registration_endpoint"], json={"redirect_uris": ["https://evil.example/cb"], "client_name": "X"})
    assert bad.status_code == 400, bad.text
    reg = requests.post(meta["registration_endpoint"], json={"redirect_uris": ["http://localhost:9999/cb"], "client_name": "Claude-Test",
                        "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
    assert reg.status_code == 201, reg.text
    cid = reg.json()["client_id"]
    ver = base64.urlsafe_b64encode(os.urandom(40)).decode().rstrip("=")
    chal = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")
    def authorize():
        q = {"response_type": "code", "client_id": cid, "redirect_uri": "http://localhost:9999/cb", "code_challenge": chal,
             "code_challenge_method": "S256", "state": "st1", "scope": "hub", "resource": B + "/mcp"}
        anon = requests.get(meta["authorization_endpoint"], params=q)
        assert "/login" in anon.url, anon.url          # ohne Login keine Zustimmung
        r = s.get(meta["authorization_endpoint"], params=q)
        assert "Claude-Test" in r.text and "/consent" in r.url, r.url
        r = s.post(r.url, data={"csrf": csrf(r.text), "action": "approve"}, allow_redirects=False)
        cb = parse_qs(urlparse(r.headers["location"]).query)
        assert cb["state"] == ["st1"] and r.headers["location"].startswith("http://localhost:9999/cb"), r.headers
        return {"grant_type": "authorization_code", "code": cb["code"][0], "redirect_uri": "http://localhost:9999/cb", "client_id": cid}
    assert requests.post(meta["token_endpoint"], data=dict(authorize(), code_verifier="falsch" * 10)).status_code == 400
    tokreq = authorize()
    tok = requests.post(meta["token_endpoint"], data=dict(tokreq, code_verifier=ver))
    assert tok.status_code == 200, tok.text
    tok = tok.json()
    assert requests.post(meta["token_endpoint"], data=dict(tokreq, code_verifier=ver)).status_code == 400  # Code nur einmal

    def rpc(method, params=None, token=None, rid=1):
        h = {"Authorization": "Bearer " + (token or tok["access_token"]), "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": "2025-06-18"}
        return requests.post(B + "/mcp", json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}, headers=h)
    r = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "mcp-hub", r.text
    assert "Daten Dritter" in r.json()["result"]["instructions"]
    names = [t["name"] for t in rpc("tools/list").json()["result"]["tools"]]
    assert len(names) == 167 and "mail_send" in names and "heartbeat" in names and "family_plan" in names, names
    r = rpc("tools/call", {"name": "list_services", "arguments": {}}).json()["result"]
    assert not r.get("isError") and "cloud" in r["content"][0]["text"], r
    r = rpc("tools/call", {"name": "calendar_events", "arguments": {"service": "cloud", "start": "2026-11-01", "end": "2027-01-01"}}).json()["result"]
    assert "Urlaub" in r["content"][0]["text"], r
    r = rpc("tools/call", {"name": "mail_folders", "arguments": {"service": "cloud"}}).json()["result"]
    assert r["isError"] and "kein Mailkonto" in r["content"][0]["text"], r
    assert rpc("ping", token="falsches-token").status_code == 401
    sch = [t for t in rpc("tools/list").json()["result"]["tools"] if t["name"] == "mail_send"][0]["inputSchema"]["properties"]
    assert "files" in sch and "attach_from_uid" in sch, sch

    new = requests.post(meta["token_endpoint"], data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid})
    assert new.status_code == 200, new.text
    assert rpc("ping").status_code == 401                      # altes Zugriffstoken ist nach dem Wechsel ungültig
    assert requests.post(meta["token_endpoint"], data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid}).status_code == 400
    tok = new.json()
    assert rpc("ping").status_code == 200

    home = s.get(B + "/")
    assert "Claude-Test" in home.text
    r = s.post(B + "/settings", data={"csrf": csrf(home.text), "action": "lock"})
    assert "Gesperrt" in r.text and rpc("ping").status_code == 401
    assert requests.post(meta["token_endpoint"], data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid}).status_code == 400
    print("Web-Login, TOTP, OAuth, MCP, Token-Wechsel, Notschalter: ok")
finally:
    proc.terminate()
