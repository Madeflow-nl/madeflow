#!/usr/bin/env bash
#
# Pre-commit hook: regrowth-guard voor docs/reference/UI_PRELUDE.md.
#
# De PRELUDE is bewust kort: het destillaat dat bij ELK UI-klusje geladen wordt.
# Een naslag-document groeit altijd weer aan; deze hook houdt het tegen. Boven
# het budget blokkeert de commit. Kort in, OF verplaats detail naar de dikke
# naslag (DESIGN_SYSTEM.md, BACKOFFICE_UI_KIT.md) - de PRELUDE blijft het
# destillaat, geen tweede handboek.
#
# Ontsnapping voor een bewuste uitzondering: `git commit --no-verify`.
#
# WAAROM: de PRELUDE werkt alleen als hij klein genoeg blijft om echt geladen te
# worden. Zelfde patroon als scripts/check_claudemd_size.sh. Budget via env
# PRELUDE_BUDGET (default 100) overschrijfbaar voor tests.

set -uo pipefail

BUDGET="${PRELUDE_BUDGET:-100}"
FILE="docs/reference/UI_PRELUDE.md"

LINES=$(wc -l < "$FILE" 2>/dev/null | tr -d ' ')
LINES=${LINES:-0}

if [ "$LINES" -le "$BUDGET" ]; then
    exit 0
fi

echo ""
echo "=== UI_PRELUDE.md TE LANG: $LINES regels (budget $BUDGET) ==="
echo ""
echo "De PRELUDE is bewust kort (het destillaat). Kort in, of verplaats detail"
echo "naar de dikke naslag (DESIGN_SYSTEM.md, BACKOFFICE_UI_KIT.md) en laat hier"
echo "alleen de regel + een pointer achter."
echo ""
echo "Bewuste uitzondering? git commit --no-verify, met de reden in de message."
echo ""
exit 1
