# Änderungen

## 3.7 (2026-12-26)
- WordPress: **Newsletter über MailPoet**. Auflisten, lesen, als Entwurf anlegen und ändern, für einen Termin einplanen,
  Einplanung aufheben (`newsletter_list`, `newsletter_read`, `newsletter_create_draft`, `newsletter_update_draft`,
  `newsletter_schedule`, `newsletter_unschedule`). Einplanen und Aufheben nur nach Freigabe, sofort versenden geht nicht.
- Dafür braucht der Blog einmalig das Plugin „MCP-Hub für MailPoet“ aus `wordpress-plugin/`.

## 3.6 (2026-12-20)
- Neuer Dienst **GitLab**: Projekte, Meilensteine, Issues, Labels und Kommentare lesen; Meilensteine und Issues
  anlegen, ändern, schließen und wieder öffnen; Issues kommentieren; Labels anlegen (12 Werkzeuge `gitlab_*`).
- `gitlab_overview` liefert das Gesamtbild fürs Projekt-Cockpit in einem Aufruf: Projekte parallel abgefragt
  (höchstens 5 gleichzeitig), 60 Sekunden zwischengespeichert, nach jeder Änderung über den Hub sofort neu.
- Zugriff nur auf Projekte, in denen der Hub-User Mitglied ist, nie auf archivierte; Admin-Token und Token ohne
  Scope `api` lehnt der Verbindungstest ab. Gelöscht wird nichts; Änderungen lassen sich mit `action_undo` zurücknehmen
  (angelegte Meilensteine und Issues werden dabei geschlossen).

## 3.5 (2026-12-14)
- Deck: Boards und Labels anlegen und ändern, Karten zwischen Boards verschieben, Fälligkeits-Überblick.

## 3.4 (2026-12-11)
- WordPress: Seiten, Kommentare, Kategorien, Medien; mit „Website verwalten“ Einstellungen, Menüs, Vorlagen,
  Stile, Widgets und Plugins ein-/ausschalten, alles öffentlich Sichtbare nur nach Freigabe.

## 3.3 (2026-12-11)
- Neuer Dienst WordPress-Blog: Beiträge lesen, Entwürfe aus Markdown, Bilder hochladen, veröffentlichen nach Freigabe.

## 3.2 (2026-12-10)
- Nextcloud: Kochbuch (Cookbook) und Familytable.

## 3.1 (2026-12-09)
- Uptime-Kuma-Lebenszeichen (`heartbeat`).
