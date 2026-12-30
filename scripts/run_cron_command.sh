#!/bin/sh
test -f /app/.env.cron || { echo "FATAL: /app/.env.cron not found" >&2; exit 1; }
set -a
. /app/.env.cron
set +a
cd /app

# Een tweede installatie op dezelfde machine (klantenlaag) start haar taken later, zodat de
# pieken op het hele en halve uur niet samenvallen met die van de eerste installatie (24 nov 2026:
# beide crons samen om 18:00 = ~40 Django-processen, geheugen op, backoffice onbereikbaar).
case "${CRON_VERTRAGING:-0}" in
    '' | 0 | *[!0-9]*) ;;
    *) sleep "$CRON_VERTRAGING" ;;
esac

# Naam van het slot per taak (met argumenten); de tijdslimiet ruimt een hangende run op.
taak=$(printf '%s' "$*" | tr -c 'A-Za-z0-9_-' '_')
case "$1" in
    run_code_audit | run_superaudit) limiet=7200 ;;
    *) limiet=1800 ;;
esac

geldtaak=nee
# Geheugen (21 dec 2026): op het hele uur starten ~12 Django-processen tegelijk in een
# container van 1,5 GB. Raakt die vol, dan schiet de kernel zonder waarschuwing het
# proces met de hoogste oom-score af; zo stierf de verzamelfactuur-run halverwege (geen
# traceback, geen eindregel). Taken die elk kwartier of uur terugkomen, krijgen daarom
# een hogere score, zodat de kernel eerst die kiest en de geld-taken blijven staan.
# Verhogen mag elk proces; verlagen niet (geen CAP_SYS_RESOURCE), dus het is omgekeerd.
case "$1" in
    generate_invoices | send_invoice_reminders | reconcile_invoice_payments | \
        sync_accounting_paid | batch_sync_accounting | retry_accounting_syncs | \
        generate_daily_revenue | sync_mollie_payouts | controleer_factuurrun | \
        sync_accounting_payments | check_pending_payments | reconcile_btcpay_invoices) geldtaak=ja ;;
    *) echo 500 > "${CRON_OOM_SCORE_PAD:-/proc/self/oom_score_adj}" 2>/dev/null || true ;;
esac

# Eén slot per taak (fd 9): loopt de vorige run nog, dan slaan we deze over.
exec 9>"${CRON_SLOTMAP:-/tmp}/cron-${taak}.lock"
if ! flock -n 9; then
    echo "CRON_OVERGESLAGEN: $* loopt nog ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
    exit 0
fi

# Globaal maximum (21 dec 2026): spreiden over de minuten alleen is niet genoeg, want een
# trage taak loopt over in de volgende. Hooguit CRON_MAX_TEGELIJK Django-taken tegelijk,
# elk ~150 MB piek (gemeten op test, 21 dec 2026: 143-151 MB) in een container van 1,5 GB;
# 4 + het geldslot is ~750 MB, met ruimte voor een zwaardere taak. Een taak pakt het eerste vrije slot
# (fd 8, vrij zodra dit proces eindigt) of wacht met jitter tot CRON_SLOT_WACHTTIJD.
# Geldtaken proberen eerst hun eigen extra slot, zodat ze nooit achter kwartiertaken
# verhongeren. Lukt het niet, dan een CRON_GEEN_SLOT-regel en een melding, nooit stil.
max=${CRON_MAX_TEGELIJK:-4}
case "$max" in
    0 | *[!0-9]*) max=4 ;;
esac
wachttijd=${CRON_SLOT_WACHTTIJD:-600}
case "$wachttijd" in
    *[!0-9]*) wachttijd=600 ;;
esac
slots=$(seq 1 "$max")
[ "$geldtaak" = ja ] && slots="geld $slots"
begin=$(date +%s)
slot=
while :; do
    for s in $slots; do
        exec 8>"${CRON_SLOTMAP:-/tmp}/cron-slot-${s}.lock"
        if flock -n 8; then
            slot=$s
            break 2
        fi
        exec 8>&-
    done
    if [ $(($(date +%s) - begin)) -ge "$wachttijd" ]; then
        break
    fi
    r=$(od -An -N1 -tu1 /dev/urandom | tr -dc 0-9)
    sleep "$((1 + ${r:-0} % 3)).$((${r:-0} % 10))"
done
if [ -z "$slot" ]; then
    echo "CRON_GEEN_SLOT: $* geen vrij slot na ${wachttijd}s (max ${max}) ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
    timeout -k 10 120 python manage.py meld_cron_afgebroken --rc 75 -- "$@" 2>&1 \
        || echo "CRON_MELDING_MISLUKT: $* rc=75"
    exit 75
fi
gewacht=$(($(date +%s) - begin))
if [ "$gewacht" -ge 60 ]; then
    echo "CRON_GEWACHT: $* ${gewacht}s op slot ${slot} ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
fi

# Via run_cron: elke cron-logregel krijgt een correlation-id (cron-<uuid>).
rc=0
timeout -k 60 "$limiet" python manage.py run_cron "$@" 2>&1 || rc=$?
if [ "$rc" -eq 124 ]; then
    echo "CRON_TIJDSLIMIET: $* gestopt na ${limiet}s ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
fi
# Een taak die niet netjes eindigt, mag nooit stil blijven (21 dec 2026: rc 137 na een
# OOM-kill stond nergens). Altijd een logregel met de code, en een melding via een vers
# proces: Sentry, platformmail en bij de factuurrun een melding in de backoffice.
if [ "$rc" -ne 0 ]; then
    if [ "$rc" -gt 128 ]; then
        reden="signaal $((rc - 128)) (9 = kill, meestal geheugen vol)"
    else
        reden="exitcode $rc"
    fi
    echo "CRON_AFGEBROKEN: $* rc=$rc, $reden ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
    timeout -k 10 120 python manage.py meld_cron_afgebroken --rc "$rc" -- "$@" 2>&1 \
        || echo "CRON_MELDING_MISLUKT: $* rc=$rc"
fi
exit "$rc"
