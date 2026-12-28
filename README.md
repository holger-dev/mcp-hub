# MCP-Hub

Ein kleiner Server, über den Claude auf deine Mailkonten, Kalender und Kontakte zugreift,
unabhängig davon, ob dein Rechner läuft. Du bindest die Dienste in einer Weboberfläche an,
Claude verbindet sich einmalig als eigener Connector.

## Installation

Voraussetzungen: ein frischer Debian- oder Ubuntu-Server und ein DNS-A-Eintrag der Domain
(z. B. `mcp.example.de`) auf dessen IP-Adresse.

```
scp install.sh root@SERVER:/root/
ssh root@SERVER bash /root/install.sh
```

Das Skript installiert Docker, richtet Firewall und automatische Sicherheitsupdates ein,
erzeugt die Schlüssel, startet den Hub hinter Caddy (HTTPS-Zertifikat automatisch) und fragt
am Ende dein Passwort für die Weboberfläche ab. Erneutes Ausführen einer neueren `install.sh`
aktualisiert die Software, `.env` und Daten bleiben erhalten.

Danach:

1. `https://DOMAIN` öffnen, anmelden, Zwei-Faktor-Code (Authenticator-App) einrichten.
2. Dienste anbinden. Überall App-Passwörter verwenden, wo der Anbieter sie anbietet.
3. In Claude (am Rechner, nicht in der Mobil-App) einen eigenen Connector hinzufügen:
   Adresse `https://DOMAIN/mcp`, die Felder für OAuth-Client-ID und -Secret leer lassen.
   Beim Verbinden landest du auf dem Hub und bestätigst dort die Verbindung.
4. In Claude bei den Werkzeugen des Connectors `action_confirm` und `mail_send` auf
   „jedes Mal fragen“ stellen.

## Konten

Der Hub trennt Konten vollständig: Jedes Konto hat eigene Dienste, ein eigenes Protokoll, eigene Freigaben,
eigene Sendegrenzen und eigene Claude-Verbindungen. Alle Konten benutzen dieselbe Connector-Adresse; beim
Verbinden meldet sich jede Person mit ihrem Konto am Hub an, und Claude sieht danach nur deren Dienste.

- Neue Konten gibt es nur per Einladung: Admin → „Konten“ → Einladungslink erzeugen (gilt drei Tage, einmal
  benutzbar). Die eingeladene Person vergibt ihr Passwort selbst und richtet die Zwei-Faktor-Anmeldung ein.
- Admins verwalten Konten (einladen, sperren, Zugang zurücksetzen, löschen), sehen aber weder Dienste noch
  Protokoll anderer Konten. Ein Zurücksetzen steht im Protokoll des betroffenen Kontos.
- Beim Update von 2.x wird das bisherige Konto zum Admin mit dem Benutzernamen `admin` (änderbar unter
  „Mein Konto“, vorab über `HUB_ADMIN_USER` in `.env`); Passwort, Zwei-Faktor, Dienste und Verbindungen bleiben.
  Vor dem Umstellen legt der Hub eine Kopie der Datenbank als `data/hub-vor-3.0.sqlite3` ab.

**Grenze der Trennung:** Sie gilt in der Anwendung, nicht gegenüber dem Betreiber des Servers. Alle
Zugangsdaten liegen verschlüsselt in einer Datenbank, der Schlüssel dazu in `.env` auf demselben Server,
weil der Hub auch ohne angemeldete Person für Claude arbeiten muss. Wer Root-Zugriff auf den Server hat,
kann technisch alle Konten lesen. Betreibe den Hub deshalb nur für Menschen, die dir als Betreiber vertrauen.

Kommandozeile (im Ordner des Hubs): `docker compose exec hub python -m hub.cli users | create-admin NAME |
set-password NAME | reset-totp NAME | lock [NAME]`.

## Dienste

| Art | Was Claude damit kann |
|---|---|
| Mailkonto (IMAP/SMTP) | Ordner, Suche, Lesen, Verschieben, Markieren, Ordner anlegen, Papierkorb, Entwürfe, Senden |
| Nextcloud | Kalender, Kontakte, Deck-Boards und Dateien eines Kontos (ein Eintrag für alles; Dateien einzeln einschaltbar und auf einen Ordner beschränkbar). Deck: Boards und Labels anlegen, umbenennen, archivieren; Karten auch zwischen Boards verschieben; Überblick über fällige Karten aller Boards |
| School Planner | Nextcloud-App (Häkchen am Nextcloud-Dienst): Kurse und Stunden lesen, Rückblick pro Kurs, Stunden mit Elementen und Lehrerhinweisen anlegen, ändern, verschieben, kopieren, Anhänge, Löschen nur nach Vorschau |
| NextLedger | Nextcloud-App (Häkchen am Nextcloud-Dienst): Überblick, Kunden, Vorgänge, Rechnungen, Angebote, Buchungen lesen; Kunden, Vorgänge, Buchungen mit Beleg anlegen; Rechnung und Angebot nur nach Vorschau; PDF in die Nextcloud legen |
| Kochbuch (Cookbook) | Nextcloud-App (Häkchen am Nextcloud-Dienst): Rezepte suchen und lesen, anlegen, aus dem Netz importieren, bereinigen (Zutaten, Schritte, Zeiten, Kategorien, Schlagworte), Kategorien umbenennen; Löschen nur nach Vorschau |
| Familytable | Nextcloud-App (Häkchen am Nextcloud-Dienst): Wochenplan, Vorschläge und Abstimmungen, Festlegen (auch „Spitzenreiter übernehmen“), Rückblick, Einstellungen, Einkaufsliste mit Abgleich zum Plan |
| WordPress-Blog | REST-Schnittstelle mit Anwendungspasswort. Beiträge und Seiten lesen, als Entwurf aus Markdown anlegen und ändern, veröffentlichen oder planen; Kommentare moderieren und beantworten; Kategorien anlegen; Bilder aus Nextcloud oder Mailanhang hochladen und beschriften. Mit „Website verwalten“ (Rolle Administrator): Einstellungen, Menüs und Navigation, Vorlagen und Stile (Block-Themes), Widgets, Plugins ein-/ausschalten. Alles öffentlich Sichtbare nur nach Vorschau und mit Rückgängig |
| Newsletter (MailPoet) | Teil des WordPress-Dienstes, braucht das Plugin „MCP-Hub für MailPoet“ aus `wordpress-plugin/` im Blog. Newsletter und Listen lesen, Entwürfe aus Markdown in der Gestaltung eines vorhandenen Newsletters anlegen und ändern; einplanen und Einplanung aufheben nur nach Vorschau |
| GitLab | REST-Schnittstelle (api/v4) mit dem Personal Access Token eines eigenen Users (kein Admin). Sichtbar sind nur Projekte, in denen dieser User Mitglied ist, archivierte nie. Projekte, Meilensteine mit Fortschritt, Issues, Labels und Kommentare lesen; Meilensteine und Issues anlegen, ändern, schließen und wieder öffnen; Issues kommentieren; Labels anlegen. `gitlab_overview` liefert das Gesamtbild fürs Projekt-Cockpit in einem Aufruf (60 Sekunden zwischengespeichert). Nichts wird gelöscht |
| BookStack-Wiki | Suchen, Bücher und Seiten lesen, Seiten und Kapitel anlegen, Seiten ändern (Anmeldung per API-Token) |
| osTicket | Tickets auflisten, suchen und lesen (mit Verlauf und Anhängen), interne Notizen, Status ändern, zuweisen, Ticket anlegen; Antworten an Nutzer nur nach Vorschau. Braucht das Plugin „Hub API“ aus `osticket-plugin/` in osTicket |
| Kuma-Lebenszeichen | Werkzeug `heartbeat(name, status, msg)` meldet an Uptime-Kuma-Push-Monitore, ob eine geplante Aufgabe gelaufen ist (`up`) oder gescheitert (`down` mit kurzer Meldung). Im Dienst stehen die Kuma-Adresse und je Zeile `name=token`; die Tokens bleiben verschlüsselt im Hub. Recht „Organisieren“ = Lebenszeichen senden |
| Apple iCloud | Kalender und Kontakte (Apple-ID plus anwendungsspezifisches Passwort) |
| Anderer Server | beliebige CalDAV-/CardDAV-Adressen |

Rechte je Dienst: **Lesen**, **Organisieren**, **Entwürfe**, **Senden**. Was nicht angehakt ist,
kann Claude nicht.

Kontakte von einem Dienst in einen anderen umziehen (z. B. iCloud nach Nextcloud) erledigt das
Werkzeug `contacts_copy`: Die vCards werden direkt zwischen den Servern übertragen, samt Fotos,
Dubletten werden übersprungen, die Quelle bleibt unverändert.

## Sicherheit

- Zugangsdaten liegen verschlüsselt in `data/hub.sqlite3`. Der Schlüssel steht nur in `.env`.
- Weboberfläche: Passwort plus TOTP, Sperre nach fünf Fehlversuchen je Adresse.
- Claude-Verbindung: OAuth mit PKCE. Registrieren dürfen sich nur Clients mit den
  Rückruf-Adressen von Claude. Zugriffstoken gelten eine Stunde, liegen nur als Hash vor.
- Senden, Löschen und Verschiebungen ab 50 Mails laufen zweistufig: Vorschau, dann Freigabe.
  In der Übersicht lässt sich einstellen, dass die Freigabe nur in der Weboberfläche gilt.
  Das ist die strengere Variante, weil sie nicht von Claude selbst ausgelöst werden kann.
- Gelöscht wird bei Mails nur in den Papierkorb. Änderungen an Terminen und Kontakten, das
  Verschieben von Mails und Kopieraktionen lassen sich im Protokoll rückgängig machen.
- Notschalter in der Übersicht oder per Kommandozeile trennt alle Verbindungen sofort.
- Inhalte fremder Mails können versuchen, Claude Anweisungen unterzuschieben. Der Hub weist
  Claude an, sie als Daten zu behandeln; verlassen solltest du dich auf die Freigabestufe.

## Betrieb

```
cd /opt/mcp-hub
docker compose logs -f hub                       # Logs
docker compose exec hub python -m hub.cli lock   # Notschalter
docker compose exec hub python -m hub.cli set-password
docker compose exec hub python -m hub.cli reset-totp
```

Sicherung: `.env` und `data/hub.sqlite3`. Ohne `HUB_MASTER_KEY` aus `.env` sind die
gespeicherten Zugangsdaten nicht wiederherstellbar.

Entwicklung, Tests und Veröffentlichung neuer Versionen: siehe [docs/ENTWICKLUNG.md](docs/ENTWICKLUNG.md),
was sich je Version geändert hat: [CHANGELOG.md](CHANGELOG.md).

## Stand der Prüfung

`python tests/test_kuma.py` prüft das Werkzeug `heartbeat` gegen einen Test-Kuma.
`python tests/test_accounts.py` prüft die Trennung der Konten und den Umstieg von 2.x.
`python tests/test_all.py` prüft Parser, alle Mail-, Kalender- und Kontaktwerkzeuge gegen
eingebaute Test-Server, dazu Deck, Dateien, Wiki, osTicket, WordPress, GitLab und die Nextcloud-Apps School Planner,
NextLedger, Kochbuch und Familytable, sowie Login, OAuth, MCP-Endpunkt, Token-Wechsel und Notschalter.
Nicht geprüft sind echte Server: IServ, Nextcloud, iCloud und der SMTP-Versand können sich in
Einzelheiten anders verhalten. Deshalb beim ersten Dienst mit Lesen beginnen.

## Grenzen dieser Version

- GitLab: Code, Branches, Merge Requests, Pipelines, CI-Variablen, Projekteinstellungen und Mitglieder fasst der Hub
  nicht an, und er löscht nichts. Darum lassen sich Kommentare und neue Labels nicht zurücknehmen; angelegte
  Meilensteine und Issues werden beim Rückgängigmachen geschlossen.
- Newsletter: nur Standard-Newsletter des klassischen MailPoet-Editors (bei solchen aus dem Block-Editor lässt sich der
  Inhalt nicht ändern). Sofort versenden, Testmails, Abonnenten verwalten und endgültiges Löschen gibt es nicht.
- Blog: Plugins installieren oder löschen, Themes wechseln, Theme-Dateien (PHP/CSS) bearbeiten und Benutzer verwalten
  gehen bewusst nicht. Veröffentlichen lässt sich nicht zurücknehmen (Feeds und Benachrichtigungen sind raus).

- Deck: Boards und Labels lassen sich nicht löschen (nur archivieren bzw. umbenennen). Lässt die Deck-Version
  keinen Board-Wechsel zu, entsteht im Ziel eine Kopie, das Original wird archiviert; Anhänge wandern dabei nicht mit.
- Serientermine: lesen, Titel/Ort/Beschreibung ändern und ganze Serie löschen geht; neu anlegen
  und Zeiten ändern noch nicht.
- Mail-Anhänge werden aufgelistet, aber nicht geöffnet oder verschickt.
- Anmeldung mit Passkey gibt es noch nicht (Passwort plus TOTP).
- Konten, die nur OAuth zulassen (z. B. Microsoft 365 ohne App-Passwort), lassen sich nicht anbinden.

## Lizenz

Der MCP-Hub steht unter der [MIT-Lizenz](LICENSE), Copyright (c) 2026 Holger Heidkamp. Zwei Teile stehen unter der
GNU GPL ([Text](LICENSES/GPL-2.0.txt)) und gehören nicht zum laufenden Hub:

- `wordpress-plugin/mcp-hub-mailpoet/`: GPL-2.0-or-later, weil es als Plugin in WordPress und MailPoet läuft.
- `tests/php/inc/class.dispatcher.php` und `class.signal.php`: Dateien aus osTicket 1.17.7, Copyright (c) 2006-2013
  osTicket, GPL. Sie dienen nur als Testhilfe.
