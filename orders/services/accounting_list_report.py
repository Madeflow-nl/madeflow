"""De nachtelijke melding van de boekingenlijst aan MadeFlow-beheer (ADR-0021, regel 6).

Eén mail per nacht voor alle bakkerijen samen, alleen als er iets in staat. De stempel
van de keten wordt per bakkerij pas gezet nadat de mail is verstuurd of leeg bleek; een
mislukte mail laat de stempel dus oud, en dan meldt de controle van 23:20 het. De mail
meldt alleen: er wordt niets hersteld. Geen klantnamen of bestelnummers, alleen ids.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.conf import settings
from django.utils import timezone

from orders.models import AccountingConfig, AccountingEntry, DailyRevenue
from orders.services.accounting_entries import CHANGED_WHILE_LOCKED, GONE_WHILE_LOCKED
from orders.services.accounting_list_report_delivery import delivery_lines
from orders.services.accounting_recount import recount_list

if TYPE_CHECKING:
    from datetime import date

    from core.models import Tenant
    from orders.services.accounting_entries import CaptureResult

logger = logging.getLogger(__name__)

EMAIL_TYPE = "platform_accounting_list"
TEMPLATE = "emails/accounting_list_report.html"
# Ouder dan dit om 23:20 betekent: de keten van 22:30 is niet afgemaakt. In uren en niet
# "dezelfde dag", zodat het klopt of de cron nu op lokale tijd of op UTC loopt.
STALE_AFTER = timedelta(hours=3)


@dataclass
class TenantReport:
    """Wat er voor één bakkerij te melden is; ``lines`` leeg betekent: niets."""

    tenant_id: int
    slug: str
    lines: list[str] = field(default_factory=list)


def _percent(rate: object) -> str:
    return f"{(Decimal(str(rate)) * 100).normalize():f}%"


def build_report(tenant: Tenant, capture: CaptureResult | None, today: date) -> TenantReport | None:
    """Leg de lijst naast de bestelregels en verzamel wat niet klopt. Schrijft niets.

    ``None`` voor een bakkerij zonder ingangsdatum: die doet niet mee en krijgt geen stempel.
    """
    config = AccountingConfig.objects.filter(tenant=tenant).first()
    if config is None or config.list_from is None:
        return None
    report = TenantReport(tenant_id=tenant.pk, slug=tenant.slug)
    reasons = {
        source: (outcome, reason)
        for source, outcome, reason in (capture.problems if capture else [])
    }
    with_entry = set(
        AccountingEntry.objects.dagomzet().filter(tenant=tenant).values_list("source", flat=True)
    )
    rows = DailyRevenue.objects.filter(tenant=tenant).order_by("pk")
    for row in rows:
        if row.effective_booking_date < config.list_from or row.pk in with_entry:
            continue
        reason = reasons.pop(row.pk, ("", ""))[1]
        report.lines.append(
            f"Dagomzet {row.pk} (omzetdag {row.date}) heeft geen regel"
            + (f": {reason}." if reason else ".")
        )
    for source, (outcome, reason) in sorted(reasons.items()):
        if outcome == CHANGED_WHILE_LOCKED:
            text = "is gewijzigd terwijl de bron vastligt; de regel die vastligt blijft gelden"
        elif outcome == GONE_WHILE_LOCKED:
            text = "bestaat niet meer terwijl er een verzendpoging is"
        else:
            text = f"vastleggen mislukt: {reason}"
        report.lines.append(f"Dagomzet {source} {text}.")
    result = recount_list(tenant, config.list_from, today - timedelta(days=1))
    for diff in result.differences:
        report.lines.append(
            f"{diff.day} {_percent(diff.rate)}: lijst {diff.booked}, bestelregels "
            f"{diff.from_orders}, verschil {diff.delta}."
        )
    for pk, status, day in result.misplaced.values_list("pk", "status", "daily_revenue__date"):
        report.lines.append(
            f"Bestelling {pk} ({status}) hangt aan de dagomzet van {day} en hoort daar niet."
        )
    report.lines += delivery_lines(tenant, config)
    return report


def failed_report(tenant: Tenant) -> TenantReport:
    """De natelling zelf mislukte voor deze bakkerij: ook dat staat in de mail."""
    return TenantReport(tenant.pk, tenant.slug, ["De natelling zelf is mislukt; zie het log."])


def report_text(reports: list[TenantReport]) -> str:
    """De melding als platte tekst (proefrun en log)."""
    return "\n".join(
        f"{report.slug}:\n" + "\n".join(f"  - {line}" for line in report.lines)
        for report in reports
        if report.lines
    )


def _send(subject: str, intro: str, sections: list[TenantReport]) -> bool:
    from notifications.services import send_email

    recipient: str = getattr(settings, "PLATFORM_DIGEST_EMAIL", "") or ""
    if not recipient:
        logger.error("platform_ontvanger_ontbreekt", extra={"email_type": EMAIL_TYPE})
        return False
    try:
        return bool(
            send_email(
                template_name=TEMPLATE,
                context={"subject": subject, "intro": intro, "sections": sections},
                recipient_email=recipient,
                email_type=EMAIL_TYPE,
            )
        )
    except Exception:
        logger.exception("accounting_list_mail_mislukt")
        return False


def send_report_and_stamp(reports: list[TenantReport]) -> bool:
    """Verstuur de ene mail en zet daarna de stempels. Geeft terug of de keten af is.

    Niets te melden: geen mail, wel stempels. Mail mislukt: geen enkele stempel.
    """
    # audit: geen gebruikersactie - slot van de nachtketen
    filled = [report for report in reports if report.lines]
    if filled:
        count = sum(len(report.lines) for report in filled)
        subject = f"[MadeFlow] Boekingenlijst: {count} punten bij {len(filled)} bakkerij(en)"
        intro = (
            "De nachtelijke natelling van de boekingenlijst vond het volgende. Er is niets "
            "hersteld; een punt blijft elke nacht terugkomen tot de oorzaak weg is."
        )
        if not _send(subject, intro, filled):
            return False
    # tenant-unscoped: de stempel van precies de bakkerijen uit deze run, op hun eigen id
    AccountingConfig.objects.filter(tenant_id__in=[report.tenant_id for report in reports]).update(
        list_chain_ran_at=timezone.now()
    )
    return True


def chain_is_stale(ran_at: datetime | None, now: datetime) -> bool:
    """Is de keten te lang geleden afgemaakt (of nooit)?"""
    return ran_at is None or now - ran_at > STALE_AFTER


def stale_chains(now: datetime, slug: str | None = None) -> list[AccountingConfig]:
    """De instellingen met een ingangsdatum waarvan de stempel te oud is.

    Bedoeld voor de cron van 23:20, vijftig minuten na de keten. Overdag met de hand
    gedraaid is de stempel van de vorige nacht altijd ouder dan drie uur.
    """
    # tenant-unscoped: platformbewaking over alle bakkerijen met een ingangsdatum
    configs = AccountingConfig.objects.filter(list_from__isnull=False, tenant__is_demo=False)
    if slug:
        configs = configs.filter(tenant__slug=slug)
    return [
        config
        for config in configs.select_related("tenant")
        if chain_is_stale(config.list_chain_ran_at, now)
    ]


def report_stale_chains(now: datetime, slug: str | None = None) -> list[str]:
    """Meld aan beheer welke bakkerijen met een ingangsdatum geen verse stempel hebben."""
    # audit: geen gebruikersactie - bewaking van de nachtketen om 23:20
    stale = [
        TenantReport(
            config.tenant_id,
            config.tenant.slug,
            [
                "De nachtketen van de boekingenlijst is niet afgemaakt (laatste keer: "
                f"{config.list_chain_ran_at or 'nooit'})."
            ],
        )
        for config in stale_chains(now, slug)
    ]
    if stale:
        _send(
            f"[MadeFlow] Boekingenlijst: nachtketen niet afgemaakt bij {len(stale)} bakkerij(en)",
            "De dagomzet, het vangnet, de natelling of de melding is vannacht niet (helemaal) "
            "gelopen. Kijk in het cron-log en draai generate_daily_revenue opnieuw.",
            stale,
        )
    return [report.slug for report in stale]
