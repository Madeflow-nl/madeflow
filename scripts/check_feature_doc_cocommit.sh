#!/usr/bin/env bash
# Feature-doc co-commit check (Tier 0.4 hard-fail hook).
#
# Doel: voorkomen dat service-code wijzigt zonder dat de bijbehorende
# feature-doc in docs/features/ in dezelfde commit wordt bijgewerkt.
# Dit vangt "doc-drift" waarbij docs maanden later verouderd zijn en
# niemand nog durft te vertrouwen wat er staat.
#
# Match-regels:
#   - Service files: <app>/services/*.py  OF  <app>/services.py
#   - Feature docs:  docs/features/*.md   (README.md en TEMPLATE.md tellen niet)
#
# Exit:
#   0 = ok (geen service change, OF service change mee met feature doc,
#          OF commit-message-prefix is refactor/chore/docs/test/style/ci/
#          build/perf/revert per Conventional Commits)
#   1 = fail (service change zonder feature doc bij feat/fix/etc)
#
# Conventional Commits skip:
# Pure refactor/chore/docs/test/style/ci/build/perf/revert commits hebben
# per definitie geen gedragswijziging die een feature-doc raakt. De hook
# leest het commit-message subject uit `.git/COMMIT_EDITMSG` (door git
# geschreven voor pre-commit hooks draaien bij `git commit -m`) en skipt
# als de prefix matcht. Bij interactieve commits (zonder -m) waarbij
# COMMIT_EDITMSG nog niet bestaat, valt de check terug op de bestaande
# logica.
#
# Echte escape-hatch (zelden nodig): `git commit --no-verify`.
#
# Zie docs/WERKWIJZE.md "Definition of Done" voor de achtergrond.

set -euo pipefail

STAGED=$(git diff --cached --name-only --diff-filter=d)

if [[ -z "$STAGED" ]]; then
    exit 0
fi

# Conventional-commits skip: lees subject uit COMMIT_EDITMSG (door git
# geschreven bij `git commit -m`). Subject = eerste niet-comment niet-lege regel.
COMMIT_MSG_FILE="$(git rev-parse --git-path COMMIT_EDITMSG)"
if [[ -f "$COMMIT_MSG_FILE" ]]; then
    SUBJECT=$(grep -m1 -v '^#' "$COMMIT_MSG_FILE" | grep -m1 -v '^$' || true)
    if [[ "$SUBJECT" =~ ^(refactor|chore|docs|test|style|ci|build|perf|revert)(\(.+\))?(!)?: ]]; then
        exit 0
    fi
fi

# Match <app>/services/<iets>.py of <app>/services.py
# Eerste segment is de app-naam (geen slash), daarna services(/.*)?.py
SERVICE_CHANGED=$(echo "$STAGED" | grep -E '^[^/]+/services(/.*)?\.py$' || true)

if [[ -z "$SERVICE_CHANGED" ]]; then
    exit 0
fi

# Match docs/features/*.md maar exclude README en TEMPLATE
FEATURE_DOC_CHANGED=$(
    echo "$STAGED" \
        | grep -E '^docs/features/.*\.md$' \
        | grep -vE '^docs/features/(README|TEMPLATE)\.md$' \
        || true
)

if [[ -n "$FEATURE_DOC_CHANGED" ]]; then
    exit 0
fi

echo "=============================================================="
echo "FEATURE-DOC CO-COMMIT CHECK FAILED"
echo "=============================================================="
echo ""
echo "Deze commit wijzigt service-code zonder bijbehorende feature-doc"
echo "update in docs/features/:"
echo ""
echo "$SERVICE_CHANGED" | sed 's/^/  - /'
echo ""
echo "Opties:"
echo "  1. Voeg de relevante docs/features/<naam>.md update toe aan"
echo "     deze commit. Bewerk een bestaand doc, of maak een nieuw"
echo "     doc uit docs/features/TEMPLATE.md."
echo ""
echo "  2. Als deze wijziging bewust geen doc-impact heeft (type hint,"
echo "     docstring fix, interne refactor zonder gedragswijziging),"
echo "     gebruik dan:"
echo "       git commit --no-verify"
echo "     en leg in de commit message uit waarom de wijziging geen"
echo "     feature-doc update vereist."
echo ""
echo "Zie docs/WERKWIJZE.md 'Definition of Done' voor context."
echo "=============================================================="
exit 1
