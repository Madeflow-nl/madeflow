"""Dagelijkse herinneringsladder: verstuur R1/R2 en zet aanmaningen klaar.

Draait per tenant, fail-safe per factuur: één kapotte factuur mag de rest van de
run niet stilleggen. De beslissing zelf zit niet hier maar in
``orders.services.invoice_reminders.reminder_decision`` - dit commando is alleen
de loop eromheen, zodat het scherm en de mail dezelfde bron gebruiken.

Om 09:00 gepland, na de nachtelijke reconciliatie-sweeps: hoe verser de
betaalstatus, hoe kleiner de kans dat iemand een herinnering krijgt voor een
factuur die vannacht al betaald bleek.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger
from core.models import Tenant
from orders.services.invoice_reminders import (
    ReminderDecision,
    accounting_wait_days,
    reminder_decision,
    send_reminder,
)

if TYPE_CHECKING:
    from orders.models.invoice import Invoice

logger = get_logger(__name__)

#: Skip-redenen die de bakker moet zien, met de tekst voor de melding. De rest
#: (nog niet aan de beurt, betaald, concept) is normaal verloop en zou de bel
#: alleen maar vervuilen.
REPORTABLE_SKIPS = {
    ReminderDecision.SKIP_NO_EMAIL: "geen e-mailadres",
    ReminderDecision.SKIP_MISSING_REMINDER_DATE: "herinneringsdatum onbekend",
    ReminderDecision.SKIP_DIRECT_DEBIT_PENDING: "incasso onderweg",
    ReminderDecision.SKIP_WAITING_FOR_ACCOUNTING: "wacht op het boekhoudpakket",
}


@dataclass
class ReminderStats:
    """Uitkomst van één tenant-run, voor de logregel en de melding."""

    reminders_sent: int = 0
    dunning_staged: int = 0
    failed: int = 0
    errors: int = 0
    skipped_reasons: dict[str, int] = field(default_factory=dict)

    @property
    def not_reminded(self) -> int:
        return sum(self.skipped_reasons.values())


class Command(BaseCommand):
    help = "Verstuur automatische betalingsherinneringen en zet aanmaningen klaar"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Log wat er zou gebeuren zonder te versturen of op te slaan.",
        )
        parser.add_argument(
            "--tenant",
            type=str,
            help="Alleen voor specifieke tenant (slug).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        tenant_slug: str | None = options.get("tenant")

        if tenant_slug:
            tenants = Tenant.objects.filter(slug=tenant_slug)
            if not tenants.exists():
                self.stderr.write(f"Tenant met slug '{tenant_slug}' niet gevonden.")
                return
        else:
            from core.utils import get_non_demo_tenants

            tenants = get_non_demo_tenants()

        today = timezone.localdate()
        for tenant in tenants:
            stats = _process_tenant(tenant, today, dry_run)
            self.stdout.write(
                f"SEND_INVOICE_REMINDERS: tenant={tenant.slug} "
                f"sent={stats.reminders_sent} dunning={stats.dunning_staged} "
                f"failed={stats.failed} not_reminded={stats.not_reminded} "
                f"errors={stats.errors}" + (" (dry-run)" if dry_run else "")
            )
            if not dry_run:
                _alert_run_summary(tenant, stats)


def _open_invoices(tenant: Tenant) -> Any:
    """Facturen die überhaupt in aanmerking komen voor de ladder.

    Grove voorselectie op DB-niveau; de echte beslissing blijft bij
    ``reminder_decision``. Alleen onbetaald, verstuurd, geen creditnota en over
    de vervaldatum, zodat een tenant met duizenden facturen niet elke ochtend
    zijn hele historie door de beslislaag haalt.
    """
    from orders.models import Invoice

    return (
        Invoice.objects.for_tenant(tenant)
        .filter(
            is_paid=False,
            is_credit_note=False,
            sent_at__isnull=False,
            dunning_ready_at__isnull=True,
            dunning_sent_at__isnull=True,
        )
        .select_related("tenant")
        .order_by("due_date", "pk")
    )


def _process_tenant(tenant: Tenant, today: date, dry_run: bool) -> ReminderStats:
    """Loop één tenant af; een fout op één factuur stopt de run niet."""
    stats = ReminderStats()
    if tenant.payment_reminders_enabled_at is None:
        return stats

    for invoice in _open_invoices(tenant):
        try:
            _process_invoice(invoice, tenant, today, dry_run, stats)
        except Exception:
            logger.exception(
                "send_invoice_reminders_invoice_error",
                extra={"tenant": tenant.slug, "invoice_number": invoice.invoice_number},
            )
            stats.errors += 1

    return stats


def _process_invoice(
    invoice: Invoice,
    tenant: Tenant,
    today: date,
    dry_run: bool,
    stats: ReminderStats,
) -> None:
    """Beslis en voer uit voor één factuur."""
    from orders.services.aanvullende_factuur import markeer_aanvulling_voldaan

    # Aanvulling intussen aan de toonbank betaald: op betaald, geen herinnering.
    if invoice.aanvulling_op_id is not None and not dry_run and markeer_aanvulling_voldaan(invoice):
        return
    # Loopt er een automatische afschrijving, dan is het geld onderweg en zou een
    # herinnering de klant onterecht opjagen. De query hoort hier: de beslislaag
    # blijft querie-vrij.
    from payments.services_direct_debit import has_pending_direct_debit

    direct_debit_pending = has_pending_direct_debit(invoice)
    decision = reminder_decision(
        invoice,
        tenant,
        today,
        direct_debit_pending=direct_debit_pending,
        wait_days=accounting_wait_days(tenant),
    )

    if decision in REPORTABLE_SKIPS:
        label = REPORTABLE_SKIPS[decision]
        stats.skipped_reasons[label] = stats.skipped_reasons.get(label, 0) + 1
        return

    if decision == ReminderDecision.STAGE_DUNNING:
        if not dry_run:
            invoice.dunning_ready_at = timezone.now()
            invoice.save(update_fields=["dunning_ready_at", "updated_at"])
        stats.dunning_staged += 1
        logger.info(
            "invoice_dunning_staged",
            invoice_number=invoice.invoice_number,
            tenant=tenant.slug,
            dry_run=dry_run,
        )
        return

    if decision == ReminderDecision.SEND_R1:
        stage = 1
    elif decision == ReminderDecision.SEND_R2:
        stage = 2
    else:
        return

    if dry_run:
        stats.reminders_sent += 1
        logger.info(
            "invoice_reminder_dry_run",
            invoice_number=invoice.invoice_number,
            tenant=tenant.slug,
            stage=stage,
        )
        return

    if send_reminder(invoice, stage):
        stats.reminders_sent += 1
    else:
        stats.failed += 1


def _alert_run_summary(tenant: Tenant, stats: ReminderStats) -> None:
    """Eén gebundelde, wegklikbare melding per run.

    Bewust geen system-managed type (keuze 5 uit het plan): dit is een verslag
    van wat er vanochtend gebeurd is, geen open toestand die pas mag verdwijnen
    als hij opgelost is. Een run zonder nieuws maakt geen melding, anders wordt
    de bel dagelijkse ruis en kijkt niemand er meer naar.
    """
    from alerts.services import AlertService

    if not (stats.reminders_sent or stats.dunning_staged or stats.not_reminded or stats.failed):
        return

    delen: list[str] = []
    if stats.reminders_sent:
        delen.append(
            "1 herinnering verstuurd"
            if stats.reminders_sent == 1
            else f"{stats.reminders_sent} herinneringen verstuurd"
        )
    if stats.dunning_staged:
        delen.append(
            "1 factuur in aanmaning-fase"
            if stats.dunning_staged == 1
            else f"{stats.dunning_staged} facturen in aanmaning-fase"
        )
    title = ", ".join(delen) if delen else "Betalingsherinneringen"

    regels: list[str] = []
    if stats.dunning_staged:
        regels.append(
            "De aanmaning staat klaar; controleer en verstuur hem zelf via het facturenoverzicht."
        )
    if stats.not_reminded:
        redenen = ", ".join(f"{label} ({n})" for label, n in stats.skipped_reasons.items())
        regels.append(f"{stats.not_reminded} niet herinnerd: {redenen}.")
    if stats.failed:
        regels.append(
            f"{stats.failed} herinnering(en) konden niet verstuurd worden; probeer het handmatig."
        )

    AlertService.create(
        tenant=tenant,
        alert_type="payment_reminders_run",
        title=title,
        message=" ".join(regels) or "Bekijk het facturenoverzicht voor de details.",
        link="/orders/facturen/",
    )
