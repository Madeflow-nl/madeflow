"""Takenlijst: alle geplande taken op één plek (PLAN_CELERY_BEAT, 21 dec 2026).

Pure data. De vier crontabs (``scripts/crontab``, ``deploy/installaties/{klanten,demo}.crontab``,
``deploy/zelf/crontab``) en het Beat-schema volgen hieruit; ``tests/test_planning.py`` houdt ze
gelijk zolang beide routes bestaan. Zie ``docs/features/geplande-taken.md``.

Tijden zijn UTC, zoals cron ze nu plant (de cron-daemon draait op UTC; ``TZ=`` in de crontab
geldt alleen voor de taak). Beat plant ook in UTC (``CELERY_TIMEZONE``).

Profielen: ``hlw`` (scripts/crontab: MadeFlow zelf + Korenschoof), ``klanten``, ``demo`` en ``zelf``
(een bakkerij die de open versie zelf installeert).

Niet in deze lijst:
- ``scripts/backup_db.sh``: shell, blijft in de cron-container (root, Storage Box-sleutel).
- ``ALLEEN_CRON``: blijft op cron (audits tot de Mac-route, backupcontrole bij de back-up).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

HLW = "hlw"
KLANTEN = "klanten"
DEMO = "demo"
ZELF = "zelf"
PROFIELEN = (HLW, KLANTEN, DEMO, ZELF)

_ALLE = frozenset(PROFIELEN)

#: Standaard tijdslimiet (s), gelijk aan de wrapper.
LIMIET = 1800

#: Commands die alleen via cron lopen en nooit via de planning. De audits tot de Mac-route er
#: is (productowner 26 dec 2026, 2a). ``check_backup_freshness`` hoort bij de back-up: ``backup_db.sh``
#: schrijft als root met umask 077, dus alleen de cron-container kan de dumps zien.
ALLEEN_CRON = frozenset({"run_code_audit", "run_superaudit", "check_backup_freshness"})
#: Hiervan alleen in de MadeFlow-crontab (scripts/crontab).
ALLEEN_CRON_HLW = frozenset({"run_code_audit", "run_superaudit"})


@dataclass(frozen=True)
class Taak:
    """Eén geplande regel.

    ``geld``: maakt, boekt of stemt geld af. Draait op de eigen geldplek, wordt na een gedode
    worker niet automatisch herhaald (wel gemeld). ``inhalen``: mag een gemiste run bij het
    opstarten van Beat alsnog lopen; zo niet, dan vervalt een te late aflevering.
    """

    naam: str
    schema: str
    command: str
    args: tuple[str, ...] = ()
    profielen: frozenset[str] = field(default=_ALLE)
    geld: bool = False
    limiet: int = LIMIET
    inhalen: bool = True
    alleen_beat: bool = False

    @property
    def regel(self) -> str:
        """Command met argumenten, zoals in de crontab."""
        return " ".join((self.command, *self.args))

    @property
    def slot(self) -> str:
        """Slotnaam per command met argumenten (zelfde vorm als de wrapper)."""
        return "".join(c if c.isalnum() or c in "_-" else "_" for c in self.regel)


def _t(naam: str, schema: str, *args: str, **kw: object) -> Taak:
    command = naam.split("@", 1)[0]
    return Taak(naam=naam, schema=schema, command=command, args=args, **kw)  # type: ignore[arg-type]


TAKEN: tuple[Taak, ...] = (
    # Mail naar klanten
    _t("send_order_reminders", "1-59/15 * * * *"),
    _t("send_baking_reminders", "0 18 * * *", inhalen=False),
    _t("send_review_requests", "0 10 * * *", inhalen=False),
    _t("send_gift_forward_mails", "5 10 * * *"),
    _t("send_order_reminders_accounts", "30 7 * * *", inhalen=False),
    _t("process_bounce_retries", "8-59/15 * * * *"),
    _t("confirm_pending_bounce_alerts", "11-59/15 * * * *"),
    _t("send_mail_digest", "5 0 * * *", profielen=frozenset({HLW})),
    # Bestellingen en kassa
    _t("cancel_expired_orders", "0 3 * * *"),
    _t("rond_interne_bestellingen_af", "5 3 * * *"),
    _t("opschonen_verlaten_pin_orders", "24-59/30 * * * *"),
    _t("generate_recurring_orders", "4 * * * *"),
    _t("process_recurring_activations", "20 * * * *"),
    _t("expire_mandate_requests", "0 7 * * *"),
    _t("cleanup_expired_pending_modifications", "12 * * * *"),
    _t("opschonen_held_carts", "0 4 * * *"),
    _t("sluit_winkeldag", "9-59/30 * * * *"),
    _t("leg_bereiding_vast", "13-59/15 * * * *"),
    _t("refresh_demo_orders", "0 4 * * *", profielen=frozenset({DEMO})),
    # Geld
    _t("check_pending_payments", "3-59/15 * * * *", geld=True),
    _t("reconcile_btcpay_invoices", "17-59/30 * * * *", geld=True),
    _t("generate_invoices", "5 6 * * *", geld=True),
    _t("controleer_factuurrun", "35 6 * * *", geld=True),
    _t("sync_accounting_paid", "30 8 * * *", geld=True),
    _t("reconcile_invoice_payments", "45 8 * * *", geld=True),
    _t("send_invoice_reminders", "0 9 * * *", geld=True, inhalen=False),
    _t("retry_accounting_syncs", "0 22 * * *", geld=True),
    _t("batch_sync_accounting", "15 22 * * *", geld=True),
    _t("sync_accounting_payments", "6-59/15 * * * *", geld=True),
    _t("generate_daily_revenue", "30 22 * * *", geld=True),
    _t("sync_mollie_payouts", "15 23 * * *", geld=True),
    # Controle en melding
    _t("check_accounting_drift", "0 23 * * *"),
    _t("check_boeking_thuis", "20 23 * * *"),
    _t("check_billable_stranded", "30 6 * * 1"),
    _t("check_biocertificaten", "40 6 * * *"),
    _t("check_tenant_heartbeat@11", "0 11 * * *"),
    _t("check_tenant_heartbeat@17", "0 17 * * *"),
    _t("check_pakbon_print_runs@0530", "30 5 * * *"),
    _t("check_pakbon_print_runs@0630", "30 6 * * *"),
    _t("check_schoolvakantie_data", "0 8 1 5 *"),
    _t("agent_logboek_controleer", "0 4 * * *"),
    # Onderhoud
    _t("cleanup_unconfirmed_gift_grants", "10 3 * * *"),
    _t("cleanup_old_activity_logs", "30 3 1 * *", "--apply"),
    _t("agent_oproeplog_opruimen", "40 3 * * *"),
    _t("agent_logboek_anker", "0 0 * * *"),
    _t("purge_recipe_import_files", "30 2 * * *"),
    _t("archiveer_massabalans_periode", "0 5 1 * *"),
    _t("recompute_forecasts", "0 2 * * *"),
    _t("recept_versies_activeren", "5 0 * * *"),
    _t("ping_indexnow", "7 * * * *"),
    _t("sync_google_business", "0 5 * * *"),
    # Bewaking van de planning zelf: alleen zinvol als Beat plant (staat dus niet in de crontabs).
    _t("planning_controle", "10-59/15 * * * *", alleen_beat=True),
)

_PER_NAAM = {t.naam: t for t in TAKEN}

#: Commands die op de geldplek draaien.
GELD_COMMANDS = frozenset(t.command for t in TAKEN if t.geld)


def taak(naam: str) -> Taak:
    """De taak met deze naam; ``KeyError`` voor alles wat niet in de lijst staat."""
    return _PER_NAAM[naam]


def taken_voor(profiel: str) -> tuple[Taak, ...]:
    """Alle taken van één installatieprofiel."""
    if profiel not in PROFIELEN:
        raise ValueError(f"onbekend planningsprofiel: {profiel!r}")
    return tuple(t for t in TAKEN if profiel in t.profielen)


#: Queue per soort taak (eigen workers, docker-compose.prod.yml).
QUEUE_PLANNING = "planning"
QUEUE_GELD = "planning-geld"
#: Een taak met ``inhalen=False`` die later dan dit na zijn tijd start, slaat over.
INHAAL_MARGE = 30 * 60


def crontab_voor(taak_: Taak) -> object:
    """Het Celery-crontab-schema van een taak (zelfde vijf velden als de crontab)."""
    from celery.schedules import crontab

    minuut, uur, dag, maand, weekdag = taak_.schema.split()
    return crontab(
        minute=minuut, hour=uur, day_of_month=dag, month_of_year=maand, day_of_week=weekdag
    )


def beat_schema(profiel: str) -> dict[str, dict[str, Any]]:
    """``CELERY_BEAT_SCHEDULE`` voor één installatieprofiel.

    Per taak: de planningstaak met alleen de naam, de queue (geld of planning) en de
    tijdslimieten (zacht = limiet, hard = limiet + 60 s).
    """
    return {
        t.naam: {
            "task": "core.tasks.planningstaak",
            "schedule": crontab_voor(t),
            "args": (t.naam,),
            "options": {
                "queue": QUEUE_GELD if t.geld else QUEUE_PLANNING,
                "soft_time_limit": t.limiet,
                "time_limit": t.limiet + 60,
            },
        }
        for t in taken_voor(profiel)
    }
