#!/usr/bin/env bash
#
# Pre-commit hook: class-gate. Elke statische CSS-class in een staged
# backoffice- of kassa-template moet bestaan in de geladen CSS van dat gezicht
# (of in scripts/template_class_allowlist.json). Een verzonnen class blokkeert
# de commit. Webshop + platform_mail/platform_admin + de styleguide-face-
# pagina's vallen buiten scope (eigen/cross-gezicht-CSS).
#
# De extractie (class="..." vs :class, multiline, template-tags overslaan, CSS-
# selectors) zit in scripts/check_template_css_classes.py, als herbruikbare
# functies voor een latere dode-CSS-opruimtool. Alleen stdlib, geen Django.
#
# Fail-closed: een onleesbare allowlist -> lege set -> blokkeert (zie de helper).
# Bewuste uitzondering voor een echte dynamische class: zet 'm in de allowlist
# met reden (shrink-only), nooit de gate verzwakken.

set -uo pipefail

FILES=$(git diff --cached --name-only --diff-filter=ACM -- templates kassa/templates 2>/dev/null \
    | grep '\.html$' || true)

[ -z "$FILES" ] && exit 0

# shellcheck disable=SC2086  # template-paden bevatten geen spaties
python3 scripts/check_template_css_classes.py $FILES
