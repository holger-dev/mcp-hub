#!/usr/bin/env bash
# Auf dem Server im ausgecheckten Repo: neuesten Stand holen und den Hub aktualisieren.
# .env und data/ im Installationsordner (Standard /opt/mcp-hub) bleiben unberührt.
# Aufruf: sudo ./update-server.sh            (anderer Zweig: sudo ./update-server.sh testing)
set -euo pipefail
cd "$(dirname "$0")"
BRANCH="${1:-main}"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Im Repo gibt es lokale Änderungen. Bitte erst committen oder verwerfen." >&2
  exit 1
fi
git fetch --quiet origin
git checkout --quiet "$BRANCH"
git pull --ff-only --quiet origin "$BRANCH"
echo "Stand: $(git log -1 --format='%h %s')"
./build-installer.sh
bash dist/install.sh
