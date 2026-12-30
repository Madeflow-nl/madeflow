#!/usr/bin/env bash
# Pre-commit bepaalt de scope en levert staged of alle tracked tekstbestanden aan.
# De Python-scanner houdt gevonden waarden altijd uit stdout en stderr.
set -euo pipefail

exec python3 -m audit_checks.secret_guard "$@"
