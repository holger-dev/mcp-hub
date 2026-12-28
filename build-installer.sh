#!/usr/bin/env bash
# Baut dist/install.sh: Kopf aus installer/install.head.sh + Software als base64-tar.gz.
# Aufruf: ./build-installer.sh   (Version steht in installer/install.head.sh, HUB_VERSION)
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p dist
VERSION="$(sed -n 's/^HUB_VERSION="\(.*\)"/\1/p' installer/install.head.sh)"
{
  cat installer/install.head.sh
  tar --exclude='__pycache__' -cz .env.example Caddyfile Dockerfile README.md docker-compose.yml requirements.txt LICENSE LICENSES hub tests | base64
} > dist/install.sh
chmod 755 dist/install.sh
echo "dist/install.sh gebaut (Version $VERSION, $(wc -c < dist/install.sh) Bytes)"
