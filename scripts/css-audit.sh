#!/usr/bin/env bash
#
# CSS Audit Script
# Detecteert hardcoded kleuren, !important, inline styles en onbekende CSS custom properties.
#
# Twee modi:
#   ./scripts/css-audit.sh            Repo-scan: main.css + de vaste rebuilt-templates.
#                                     Volledige audit, ongewijzigd gedrag (handmatig draaien).
#   ./scripts/css-audit.sh --staged   Pre-commit-gate: beoordeelt alleen de TOEGEVOEGDE regels
#                                     van staged CSS/templates (git diff --cached), zodat
#                                     bestaande legacy nieuw werk niet blokkeert. De bevroren
#                                     nulmeting staat in docs/audit/css_audit_worklist.md
#                                     (alleen-krimpen, ADR-0007); opruimen gebeurt in eigen commits.
#
# De 4 checks (hardcoded hex, !important, inline style, onbekende custom property) en hun
# whitelists zijn in beide modi identiek; alleen de bestandsbron verschilt.
#
# Draai vanuit repo root.

set -euo pipefail

MAIN_CSS="static/css/main.css"
VIOLATIONS=0

STAGED_MODE=0
[[ "${1:-}" == "--staged" ]] && STAGED_MODE=1

# K5 token whitelist
K5_TOKENS=(
    "--color-accent"
    "--color-accent-light"
    "--color-text-accent"
    "--color-background"
    "--color-background-light"
    "--color-background-dark"
    "--color-text"
    "--color-text-light"
    "--color-border"
    "--color-border-light"
    "--color-text-button"
    "--color-button"
    "--color-button-hover"
    "--color-success"
    "--color-warning"
    "--color-warning-light"
    "--color-error"
    "--color-shadow"
    "--color-hover-tint"
    "--color-neutral"
    "--color-temp"
    "--color-split"
    "--font-family"
    "--font-heading"
    "--font-body"
    "--font-ui"
    "--layout-sidebar-width"
    "--layout-max-content-width"
    "--layout-mobile-header-height"
    "--radius-sm"
    "--radius-md"
    "--radius-lg"
    "--radius-xl"
    "--radius-pill"
    "--transition-fast"
    "--transition-base"
    "--transition-slow"
    "--space-xs"
    "--space-sm"
    "--space-md"
    "--space-lg"
    "--space-xl"
    "--space-2xl"
    # Role tokens (production matrix)
    "--role-prep-color"
    "--role-prep-bg"
    "--role-prep-border"
    "--role-main-color"
    "--role-main-bg"
    "--role-main-border"
    "--role-finish-color"
    "--role-finish-bg"
    "--role-finish-border"
    # External brand color (WhatsApp)
    "--color-whatsapp"
    # Component state tokens
    "--archived"
    "--compact"
    "--danger"
    "--primary"
    "--secondary"
    "--selectable"
    "--success"
)

# ------------------------------------------------------------------------------
# Semantische whitelists - EEN bron voor beide modi.
# DESIGN_SYSTEM staat een handvol kleuren bewust hardcoded toe: status-/badge-
# kleuren (semantisch vast, niet per tenant), sluiting-rood, en externe merk-
# kleuren (WhatsApp). Elke uitzondering hieronder heeft een reden. Uitbreiden =
# regel toevoegen met reden; nooit de check verzwakken.
# ------------------------------------------------------------------------------

# Check 1: hardcoded hex/rgba die bewust mogen blijven (fixed strings).
HEX_WHITELIST=(
    # Transparante overlays/tints - rgba met alpha kan geen solide token zijn
    'rgba(234,179,8'    'rgba(234, 179, 8'
    'rgba(90,138,74'    'rgba(90, 138, 74'
    'rgba(176,90,74'    'rgba(176, 90, 74'
    'rgba(0,0,0'        'rgba(0, 0, 0'
    'rgba(37, 211, 102'  # WhatsApp-groen overlay (extern merk)
    'rgba(82,109,72'    'rgba(82, 109, 72'  # MadeFlow-merkgroen (huisstijl sep 2026)
    # Status-/badge-kleuren - waarschuwing (geel)
    '#fff3cd' '#ffc107' '#856404'
    '#fef3c7' '#92400e' '#fde68a' '#d97706'
    # Status - succes (groen)
    '#dcfce7' '#166534' '#d8f5dd' '#215732'
    # Status - fout / sluiting-rood
    '#fee2e2' '#991b1b' '#fecaca' '#7f1d1d'
    # Status - info (blauw/indigo)
    '#dbeafe' '#1e40af' '#e0e7ff' '#3730a3'
    # Status - accent (roze)
    '#fce7f3' '#9f1239'
    # Neutrale badge-grijzen (tekst/rand)
    '#f3f4f6' '#4b5563' '#e5e7eb' '#6b7280'
    # Overige badge-tinten
    '#fbd34d' '#713f12' '#9a8d7e' '#b86e2a'
    '#f59e0b'  # warning-accent (token-fallback)
    '#6b4ea8'  # split-indicator paars (--color-split, vaste semantische kleur)
    # Mobiele orders-kaart: subtiele status-randtinten (optie C kop-balk-variant)
    '#e7d6a8' '#e4d09c' '#cadcbe' '#c2d6b4' '#ecc8b0' '#d8ddd0'
    '#fff'     # wit (basiskleur)
    '#25D366'  # WhatsApp-groen (extern merk)
    # MadeFlow-merkkleuren. Geen K5-token: het merk MadeFlow is per definitie
    # niet per-tenant instelbaar. Bron: static/landing/css/brand.css,
    # uitleg in docs/reference/BRAND_IDENTITY.md.
    '#526D48'  # Amulet verdiept (merkgroen op papier)
    '#445C3C'  # Amulet nog dieper (hover)
    '#A25A33'  # Paarl verdiept (waarschuwende/negatieve chip-tekst)
    # Rapportage-grafiek: tweede reeks (brutowinst) naast merkgroen #526D48. Paarl (#B8683D) valt
    # voor protanopie samen met het groen (dE 4,7), Marigold is te licht (2,5:1); deze amber haalt
    # beide (dE 10,5, >= 3:1), gemeten met de dataviz-validator (dec 2026).
    '#C27A2E'  # --mf-profit in static/css/backoffice/reports.css
    # Kassa-kleursets per zaak (PLAN_KEUZELIJSTEN K5a, ADR-0025): de vaste token-sets zelf in
    # static/css/kassa/uitstraling.css; een zaak kiest een set, nooit een vrije kleur.
    '#b8540f' '#f6e3d4' '#8a3f0b' '#9a460c'  # korenbruin
    '#c2263a' '#fbe3e6' '#9b1c2e' '#a11f31'  # kers
    '#5e7d2e' '#e8f0da' '#46601f' '#4d6825'  # pistache
    '#1f5f8b' '#ddebf5' '#174a6c' '#194f74'  # zee
    # Bonstrook van de kassa (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_02): papier en printerinkt van een
    # kassabon, gelijk voor elke zaak en los van de huisstijl; alleen als tokens in kassa_stijl.css.
    '#FFFEFB' '#1E211C' '#55594F' '#CFC8B8' '#BDB4A0' '#E7E1D3' '#9A9F95' '#A9ADA3'
    '#F7EBCF' '#C89A3D'  # gekozen op de bon (goud, keuzeblad handheld, PLAN_KASSA_HANDHELD C14)
)

# Check 2: !important dat mag (a11y / prefers-reduced-motion).
IMPORTANT_WHITELIST=(
    'animation-duration'        # prefers-reduced-motion
    'animation-iteration-count' # prefers-reduced-motion
    'transition-duration'       # prefers-reduced-motion
    'scroll-behavior'           # prefers-reduced-motion
)

# Check 3: inline style= dat mag (logo-sizing, JS-zichtbaarheid).
STYLE_WHITELIST=(
    'brandkit_logo'  # per-tenant logo-bron
    'logo.url'       # logo-bron
    'max-height'     # logo-sizing
    'display: none'  # JS-zichtbaarheid (progressive enhancement)
    'display:none'
    'display: contents' # x-for-wrapper (één root): de tegels blijven gridcellen
    "tafelStijl("    # tafelplan: plek van een tafel op de vloer, geen class mogelijk
    "zaalMuur.x2"    # tafelplan: de muur in aanbouw volgt de vinger
    "--ringvol"      # tafelplan: vulling van de tijdsring per tafel
    "kaartStijl("    # tafelplan: het eigenschappen-kaartje hangt aan zijn onderdeel
    "puntStijl("     # tafelplan: voorbeeld en landingsplek volgen het raster
    "ghostStijl("    # tafelplan: voorbeeld krijgt de maat van wat je plaatst
    "landingStijl("  # tafelplan: landingsplek krijgt de maat van de tafel
    "muurGhostStijl" # tafelplan: voorbeeld van deur of raam ligt op de muur
    "kleurStijl("    # tafelplan: kleurvakje toont de gekozen kleur zelf
    "vloerStijl("    # tafelplan: verhouding en raster volgen de ingestelde zaalmaat
)

# Filter: verwijder stdin-regels die een whitelist-patroon (fixed string) bevatten.
# Geeft altijd exit 0 (leeg = alles weggefilterd); de aanroeper bepaalt OK/violation.
_apply_whitelist() {
    grep -vF -f <(printf '%s\n' "$@") || true
}

# Toegevoegde regels van een staged bestand, als "regelnr: inhoud" (grep -n-stijl),
# zodat de bestaande check-pijplijnen er ongewijzigd overheen kunnen. -U0 = geen
# context, dus alleen echte toevoegingen tellen; het nieuwe-bestand-regelnummer
# komt uit de hunk-header (@@ ... +start ...).
added_lines_numbered() {
    git diff --cached -U0 -- "$1" 2>/dev/null | awk '
        /^@@/ { if (match($0, /\+[0-9]+/)) ln = substr($0, RSTART + 1, RLENGTH - 1) + 0; next }
        /^\+\+\+/ { next }
        /^\+/ { print ln ": " substr($0, 2); ln++ }
    '
}

# ------------------------------------------------------------------------------
# Staged-gate: dezelfde 4 checks, maar gevoed met de toegevoegde regels van staged
# bestanden. Backoffice+kassa-CSS = static/css/*. Webshop/platform leven elders en
# vallen vanzelf buiten scope (eigen gezicht-CSS), net als bij de class-gate.
# E-mail-templates (templates/emails/ + templates/notifications/ + platform_mail/)
# MOETEN inline-styles gebruiken - mailclients strippen externe CSS/tokens - dus
# ook buiten scope.
# ------------------------------------------------------------------------------
# De kassabon (templates/kassa/receipt_email.html) is ook een e-mailtemplate (Bon per mail).
_TPL_EXCLUDE_RE='templates/webshop/|/webshop/|templates/emails/|templates/notifications/|templates/kassa/receipt_email.html|platform_mail/|platform_admin/|backoffice/styleguide/'

run_staged() {
    local staged css_files tpl_files f hits count newprops prop k known

    staged=$(git diff --cached --name-only --diff-filter=ACM 2>/dev/null || true)
    if [[ -z "$staged" ]]; then
        echo "css-audit (staged): geen staged wijzigingen"
        return 0
    fi

    css_files=$(echo "$staged" | grep -E '^static/css/.*\.css$' || true)
    tpl_files=$(echo "$staged" | grep -E '\.html$' \
        | grep -E '^(templates|kassa/templates)/' \
        | grep -vE "$_TPL_EXCLUDE_RE" || true)

    # Check 1 - hardcoded hex op toegevoegde regels van elk staged CSS-bestand.
    for f in $css_files; do
        hits=$(added_lines_numbered "$f" | grep -E '#[0-9a-fA-F]{3,8}' | _apply_whitelist "${HEX_WHITELIST[@]}" || true)
        if [[ -n "$hits" ]]; then
            echo "Check 1 - nieuwe hardcoded hex in $f:"
            echo "$hits"
            count=$(echo "$hits" | wc -l | tr -d ' ')
            VIOLATIONS=$((VIOLATIONS + count))
        fi
    done

    # Check 3 - inline style= op toegevoegde regels van elk staged backoffice/kassa-template.
    for f in $tpl_files; do
        hits=$(added_lines_numbered "$f" | grep 'style=' | _apply_whitelist "${STYLE_WHITELIST[@]}" || true)
        if [[ -n "$hits" ]]; then
            echo "Check 3 - nieuwe inline style in $f:"
            echo "$hits"
            count=$(echo "$hits" | wc -l | tr -d ' ')
            VIOLATIONS=$((VIOLATIONS + count))
        fi
    done

    # Check 2 + 4 zijn main.css-gebonden (a11y-whitelist resp. K5-vocabulaire). pos.css
    # /cluster_b.css declareren legitiem eigen tokens, dus deze twee draaien alleen als
    # main.css zelf staged is, op zijn toegevoegde regels.
    if echo "$css_files" | grep -qx "$MAIN_CSS"; then
        hits=$(added_lines_numbered "$MAIN_CSS" | grep '!important' | _apply_whitelist "${IMPORTANT_WHITELIST[@]}" || true)
        if [[ -n "$hits" ]]; then
            echo "Check 2 - nieuwe !important in $MAIN_CSS:"
            echo "$hits"
            count=$(echo "$hits" | wc -l | tr -d ' ')
            VIOLATIONS=$((VIOLATIONS + count))
        fi
        newprops=$(added_lines_numbered "$MAIN_CSS" \
            | grep -oE '\-\-[a-zA-Z][a-zA-Z0-9-]*:' | sed 's/:$//' | sort -u || true)
        for prop in $newprops; do
            known=0
            for k in "${K5_TOKENS[@]}"; do
                if [[ "$prop" == "$k" ]]; then
                    known=1
                    break
                fi
            done
            if [[ $known -eq 0 ]]; then
                echo "Check 4 - nieuwe onbekende custom property in $MAIN_CSS: $prop"
                VIOLATIONS=$((VIOLATIONS + 1))
            fi
        done
    fi

    if [[ $VIOLATIONS -gt 0 ]]; then
        echo ""
        echo "GEBLOKKEERD: $VIOLATIONS nieuwe CSS-audit-overtreding(en) in staged werk."
        echo "  Bewust toegestaan (status-/merk-kleur)? Zet het patroon met reden in de whitelist in scripts/css-audit.sh."
        echo "  Bestaande legacy-regel? Hoort niet in een diff; raak 'm niet aan, of ruim 'm in een eigen commit op (docs/audit/css_audit_worklist.md)."
        return 1
    fi
    echo "css-audit (staged): OK"
    return 0
}

if [[ $STAGED_MODE -eq 1 ]]; then
    if run_staged; then exit 0; else exit 1; fi
fi

# ------------------------------------------------------------------------------
# Repo-scan (geen vlag): ongewijzigd gedrag. Audit main.css + de vaste rebuilt-
# templates volledig.
# ------------------------------------------------------------------------------

echo "========================================"
echo "CSS Audit"
echo "========================================"
echo ""

# ------------------------------------------------------------------------------
# Check 1: Hardcoded hex kleuren in main.css
# ------------------------------------------------------------------------------
echo "Check 1: Hardcoded hex kleuren in $MAIN_CSS"
echo "----------------------------------------"

if [[ ! -f "$MAIN_CSS" ]]; then
    echo "WARNING: $MAIN_CSS not found, skipping check"
else
    HEX_HITS=$(grep -nE '#[0-9a-fA-F]{3,8}' "$MAIN_CSS" 2>/dev/null | _apply_whitelist "${HEX_WHITELIST[@]}" || true)

    if [[ -n "$HEX_HITS" ]]; then
        echo "$HEX_HITS"
        COUNT=$(echo "$HEX_HITS" | wc -l | tr -d ' ')
        VIOLATIONS=$((VIOLATIONS + COUNT))
    else
        echo "OK"
    fi
fi
echo ""

# ------------------------------------------------------------------------------
# Check 2: !important in main.css
# ------------------------------------------------------------------------------
echo "Check 2: !important in $MAIN_CSS"
echo "----------------------------------------"

if [[ ! -f "$MAIN_CSS" ]]; then
    echo "WARNING: $MAIN_CSS not found, skipping check"
else
    IMPORTANT_HITS=$(grep -n '!important' "$MAIN_CSS" 2>/dev/null | _apply_whitelist "${IMPORTANT_WHITELIST[@]}" || true)

    if [[ -n "$IMPORTANT_HITS" ]]; then
        echo "$IMPORTANT_HITS"
        COUNT=$(echo "$IMPORTANT_HITS" | wc -l | tr -d ' ')
        VIOLATIONS=$((VIOLATIONS + COUNT))
    else
        echo "OK"
    fi
fi
echo ""

# ------------------------------------------------------------------------------
# Check 3: Inline style= in rebuilt templates only
# ------------------------------------------------------------------------------
echo "Check 3: Inline style= in rebuilt templates"
echo "----------------------------------------"

# Only audit templates that have been rebuilt per design spec
AUDITED_TEMPLATES=(
    "templates/base.html"
    "templates/orders/order_list.html"
    "templates/orders/inbox.html"
    "templates/orders/order_detail.html"
)

STYLE_VIOLATIONS=0
for template in "${AUDITED_TEMPLATES[@]}"; do
    if [[ -f "$template" ]]; then
        HITS=$(grep -n 'style=' "$template" 2>/dev/null | _apply_whitelist "${STYLE_WHITELIST[@]}" || true)
        if [[ -n "$HITS" ]]; then
            echo "$template:"
            echo "$HITS"
            COUNT=$(echo "$HITS" | wc -l | tr -d ' ')
            STYLE_VIOLATIONS=$((STYLE_VIOLATIONS + COUNT))
        fi
    fi
done

if [[ $STYLE_VIOLATIONS -eq 0 ]]; then
    echo "OK"
else
    VIOLATIONS=$((VIOLATIONS + STYLE_VIOLATIONS))
fi
echo ""

# ------------------------------------------------------------------------------
# Check 4: Onbekende CSS custom properties in main.css
# ------------------------------------------------------------------------------
echo "Check 4: Onbekende CSS custom properties in $MAIN_CSS"
echo "----------------------------------------"

if [[ ! -f "$MAIN_CSS" ]]; then
    echo "WARNING: $MAIN_CSS not found, skipping check"
else
    # Extract all CSS custom property declarations (--name:)
    CUSTOM_PROPS=$(grep -oE '\-\-[a-zA-Z][a-zA-Z0-9-]*:' "$MAIN_CSS" 2>/dev/null | \
        sed 's/:$//' | \
        sort -u || true)

    UNKNOWN_FOUND=0
    for prop in $CUSTOM_PROPS; do
        IS_KNOWN=0
        for known in "${K5_TOKENS[@]}"; do
            if [[ "$prop" == "$known" ]]; then
                IS_KNOWN=1
                break
            fi
        done
        if [[ $IS_KNOWN -eq 0 ]]; then
            echo "Unknown property: $prop"
            UNKNOWN_FOUND=$((UNKNOWN_FOUND + 1))
        fi
    done

    if [[ $UNKNOWN_FOUND -eq 0 ]]; then
        echo "OK"
    else
        VIOLATIONS=$((VIOLATIONS + UNKNOWN_FOUND))
    fi
fi
echo ""

# ------------------------------------------------------------------------------
# Summary
# ------------------------------------------------------------------------------
echo "========================================"
if [[ $VIOLATIONS -gt 0 ]]; then
    echo "AUDIT FAILED: $VIOLATIONS violation(s) found"
    exit 1
else
    echo "AUDIT PASSED: No violations found"
    exit 0
fi
