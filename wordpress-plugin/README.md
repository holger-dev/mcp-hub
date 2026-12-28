# Plugin „MCP-Hub für MailPoet“

Gibt dem MCP-Hub (ab 3.7) Zugriff auf die Newsletter in MailPoet. MailPoet bietet Anlegen und Einplanen nur für die
Browser-Oberfläche an, dort gelten Anwendungspasswörter nicht. Das Plugin legt keine Tabellen oder Einstellungen an.
Geprüft mit WordPress 7.2 und MailPoet 5.48.0.

Es stellt REST-Routen unter `/wp-json/mcp-hub/v1/newsletters` bereit. Jede verlangt eine Anmeldung mit dem MailPoet-Recht
„E-Mails verwalten“ (Administrator). Es fasst nur Standard-Newsletter an, ändert nur Entwürfe und plant nur Termine ein,
die mindestens fünf Minuten in der Zukunft liegen. Sofort versenden kann es nicht.

## Einspielen

Vorher prüfen, dass eine aktuelle Sicherung da ist. Auf dem Blog-Server (`BLOG` = Ordner der WordPress-Installation):

```
cp -r mcp-hub-mailpoet BLOG/wp-content/plugins/
chown -R www-data:www-data BLOG/wp-content/plugins/mcp-hub-mailpoet
sudo -u www-data wp --path=BLOG plugin activate mcp-hub-mailpoet
```

Kontrolle: `curl -s -o /dev/null -w '%{http_code}' https://BLOG-ADRESSE/wp-json/mcp-hub/v1/newsletters` ergibt ohne Anmeldung
401 (404 = nicht aktiv). Danach im Hub `newsletter_list` aufrufen.

Reihenfolge zum Hub-Update ist egal: Ohne Plugin melden die Newsletter-Werkzeuge nur, dass es fehlt.

## Rückweg

```
sudo -u www-data wp --path=BLOG plugin deactivate mcp-hub-mailpoet
```

Danach darf der Ordner weg. Newsletter und Einplanungen bleiben in MailPoet, wie sie sind.

## Nach MailPoet-Updates

Das Plugin ruft interne Klassen von MailPoet auf (`API\JSON\v1\Newsletters` und `SendingQueue`). Ändern die sich, melden
die Werkzeuge einen Fehler. Vor dem Einplanen liest das Plugin den gespeicherten Termin zurück und bricht sonst ab.

## Lizenz

GPL-2.0-or-later ([Text](../LICENSES/GPL-2.0.txt)), anders als der Hub selbst (MIT).
