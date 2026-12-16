#!/usr/bin/env bash
# Render build command:  bash render-build.sh
# Installs both apps' dependencies and the Mailpit binary (SMTP inbox for the demo's outgoing email).
set -euo pipefail
cd "$(dirname "$0")"

pip install -r translation-service/requirements.txt -r mock-ivanti/requirements.txt

MAILPIT_VERSION="${MAILPIT_VERSION:-v1.34.1}"
mkdir -p bin
curl -fsSL "https://github.com/axllent/mailpit/releases/download/${MAILPIT_VERSION}/mailpit-linux-amd64.tar.gz" \
  | tar -xz -C bin mailpit
chmod +x bin/mailpit
