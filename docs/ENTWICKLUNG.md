# Entwicklung und Veröffentlichung

## Aufbau

| Pfad | Inhalt |
|---|---|
| `hub/` | Server (Starlette + MCP), Weboberfläche, Werkzeuge je Dienst |
| `tests/` | Selbstständige Testskripte mit eingebauten Test-Servern (keine echten Konten) |
| `installer/install.head.sh` | Kopf des Installationsskripts (Systempakete, Schlüssel, Start) |
| `build-installer.sh` | Baut `dist/install.sh` aus Kopf + gepackter Software |
| `docs/beispiele/proxmox-override.yml` | Beispiel: Betrieb hinter einem zentralen Reverse-Proxy |

## Tests lokal

```
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt reportlab
python tests/test_kuma.py && python tests/test_accounts.py && python tests/test_all.py
```

Die Pipeline (`.gitlab-ci.yml`) führt dieselben Tests aus und baut danach `dist/install.sh`
als Artefakt.

## Neue Version

1. `HUB_VERSION` in `installer/install.head.sh` hochzählen, Änderungen im README unter
   „Grenzen dieser Version“ nachziehen.
2. Commit, Pipeline grün abwarten.
3. Tag setzen (`git tag v3.2 && git push --tags`) und das Installer-Artefakt der Pipeline
   an das Release hängen.

## Server aus dem Repo aktualisieren

Einmalig auf dem Server klonen (Lesezugriff genügt, z. B. mit einem Deploy-Token):

```
git clone https://git.example.de/USER/mcp-hub.git /root/mcp-hub-src
```

Danach bei jeder neuen Version:

```
sudo /root/mcp-hub-src/update-server.sh
```

Das Skript holt den Stand von `main` (nur Vorspulen, keine Zusammenführungen), baut
`dist/install.sh` und führt ihn aus. `.env` und `data/` in `/opt/mcp-hub` bleiben erhalten.
Nach einer Version mit neuen Werkzeugen in Claude einen neuen Chat öffnen und die Werkzeuge
im Connector erlauben.

## Betrieb hinter einem Reverse-Proxy

Macht ein vorgelagerter Proxy das TLS, `docs/beispiele/proxmox-override.yml` als
`docker-compose.override.yml` neben `docker-compose.yml` legen: Der Hub lauscht dann auf
Port 8000, der eingebaute Caddy bleibt aus.

## Was nie ins Repo gehört

`.env` (enthält `HUB_MASTER_KEY`), `data/` (Datenbank mit verschlüsselten Zugangsdaten),
Logs und echte Konten- oder Personendaten in Testdaten. `.gitignore` deckt die Dateien ab;
Testdaten verwenden Beispielnamen.
