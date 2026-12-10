#!/usr/bin/env bash
# MCP-Hub Version 3.2: Installation und Aktualisierung in einem Schritt.
#   Aufruf als root auf einem frischen Debian/Ubuntu-Server:   bash install.sh
# Erneutes Ausführen aktualisiert die Software; .env und Daten bleiben erhalten.
set -euo pipefail

DIR="${HUB_INSTALL_DIR:-/opt/mcp-hub}"
SKIP_SYSTEM="${HUB_SKIP_SYSTEM:-0}"   # 1 = nur entpacken und .env erzeugen (für Tests)
HUB_VERSION="3.2"
say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

if [ "$SKIP_SYSTEM" != "1" ] && [ "$(id -u)" != "0" ]; then
  echo "Bitte als root ausführen (sudo bash install.sh)." >&2; exit 1
fi

# ---- Domain ----
if [ -f "$DIR/.env" ]; then
  DOMAIN="$(grep '^HUB_DOMAIN=' "$DIR/.env" | cut -d= -f2)"
  say "Aktualisiere bestehende Installation für $DOMAIN"
else
  DOMAIN="${HUB_DOMAIN:-}"
  if [ -z "$DOMAIN" ]; then
    read -r -p "Domain des Hubs [mcp.example.de]: " DOMAIN
    DOMAIN="${DOMAIN:-mcp.example.de}"
  fi
fi

if [ "$SKIP_SYSTEM" != "1" ]; then
  say "Systempakete und automatische Sicherheitsupdates"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq curl ca-certificates unattended-upgrades dnsutils >/dev/null
  dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null 2>&1 || true

  if ! command -v docker >/dev/null 2>&1; then
    say "Installiere Docker"
    curl -fsSL https://get.docker.com | sh >/dev/null
  fi
  docker compose version >/dev/null 2>&1 || { echo "Docker Compose fehlt." >&2; exit 1; }

  if command -v ufw >/dev/null 2>&1; then
    say "Firewall: nur SSH, 80 und 443"
    SSH_PORT="$(echo "${SSH_CONNECTION:-x x x 22}" | awk '{print $4}')"
    ufw allow "${SSH_PORT:-22}/tcp" >/dev/null
    ufw allow 80/tcp >/dev/null
    ufw allow 443/tcp >/dev/null
    ufw --force enable >/dev/null
  fi

  MYIP="$(curl -fsS4 --max-time 5 https://api.ipify.org || true)"
  DNSIP="$(dig +short A "$DOMAIN" | tail -n1 || true)"
  if [ -n "$MYIP" ] && [ "$MYIP" != "$DNSIP" ]; then
    echo "WARNUNG: $DOMAIN zeigt auf '${DNSIP:-nichts}', dieser Server hat $MYIP."
    echo "Ohne passenden DNS-Eintrag bekommt der Hub kein HTTPS-Zertifikat."
    read -r -p "Trotzdem fortfahren? [j/N] " A; [ "$A" = "j" ] || exit 1
  fi
fi

# ---- Dateien entpacken ----
say "Entpacke nach $DIR"
mkdir -p "$DIR/data"
MARK="$(grep -an '^__ARCHIVE__$' "$0" | head -n1 | cut -d: -f1)"
rm -rf "$DIR/hub"
tail -n +"$((MARK + 1))" "$0" | base64 -d | tar -xz -C "$DIR"
chmod 700 "$DIR/data"
[ "$SKIP_SYSTEM" = "1" ] || chown 10001 "$DIR/data"

# ---- Schlüssel erzeugen (nur beim ersten Mal) ----
if [ ! -f "$DIR/.env" ]; then
  say "Erzeuge Schlüssel"
  umask 077
  {
    echo "HUB_DOMAIN=$DOMAIN"
    echo "HUB_BASE_URL=https://$DOMAIN"
    echo "HUB_MASTER_KEY=$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n')"
    echo "HUB_SESSION_SECRET=$(head -c 48 /dev/urandom | base64 | tr -d '+/=\n')"
    echo "HUB_TIMEZONE=Europe/Berlin"
  } > "$DIR/.env"
fi
chmod 600 "$DIR/.env"

[ "$SKIP_SYSTEM" = "1" ] && { echo "Fertig entpackt (Testmodus)."; exit 0; }

# ---- Starten ----
say "Baue und starte (dauert beim ersten Mal ein paar Minuten)"
cd "$DIR"
docker compose up -d --build

say "Warte auf den Dienst"
for i in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q hub)" 2>/dev/null)" = "healthy" ] && break
  sleep 2
done

ADMIN_NAME=""
if docker compose exec -T hub python -m hub.cli needs-setup 2>/dev/null; then
  EXISTING="$(docker compose exec -T hub python -m hub.cli users 2>/dev/null | awk 'NR==1{print $1}')"
  if [ -n "$EXISTING" ]; then
    ADMIN_NAME="$EXISTING"
    say "Lege das Passwort für das Konto '$ADMIN_NAME' fest"
    docker compose exec hub python -m hub.cli set-password "$ADMIN_NAME"
  else
    read -r -p "Benutzername für dein Admin-Konto [admin]: " ADMIN_NAME
    ADMIN_NAME="${ADMIN_NAME:-admin}"
    say "Lege das Passwort für das Konto '$ADMIN_NAME' fest"
    docker compose exec hub python -m hub.cli create-admin "$ADMIN_NAME"
  fi
fi

say "Konten"
docker compose exec -T hub python -m hub.cli users || true

cat <<DONE

Fertig. Installiert ist Version $HUB_VERSION.
  1. https://$DOMAIN im Browser öffnen, mit Benutzername und Passwort anmelden,
     Zwei-Faktor einrichten. Nach einem Update von 2.x heißt dein Konto "admin"
     (änderbar unter "Mein Konto"); Passwort und Zwei-Faktor sind die bisherigen.
     Weitere Konten lädst du unter "Konten" ein.
  2. Dienste anbinden (Mail, Nextcloud, iCloud).
  3. In Claude einen eigenen Connector mit dieser Adresse hinzufügen:
       https://$DOMAIN/mcp
  WICHTIG: $DIR/.env sichern. Ohne den Schlüssel darin sind die
  gespeicherten Zugangsdaten verloren.
  Logs:        cd $DIR && docker compose logs -f hub
  Notschalter: cd $DIR && docker compose exec hub python -m hub.cli lock        (alle Konten)
  Konten:      cd $DIR && docker compose exec hub python -m hub.cli users
DONE
exit 0
__ARCHIVE__
