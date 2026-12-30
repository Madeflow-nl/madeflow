"""Generate verzamelfacturen for B2B customers based on invoice frequency."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger
from core.models import Tenant

logger = get_logger(__name__)

# Batch-spreiding: de N-de auto-ingeplande factuur van een run krijgt een oplopende
# countdown (bovenop de queue-rate-limiter), zodat een grote batch niet als één bonk
# op de mail-worker landt. Gecapt zodat een grote run niet uren vooruit plant.
_BATCH_SPREAD_STEP_SEC = 0.5
_BATCH_SPREAD_MAX_BUCKETS = 20


@dataclass
class GenerationStats:
    """Tracks results per tenant for logging and summary email.

    Een aangemaakte factuur valt in precies één uitkomst: ``sent`` (auto-ingepland
    in de mail-queue; bezorging async, dead-letter vangt mislukkingen), ``not_sent``
    (auto-verzending gewenst maar mislukt/onmogelijk) of ``created`` (bewust concept:
    tenant of klant stuurt niet automatisch).
    """

    created: int = 0
    sent: int = 0
    not_sent: int = 0
    skipped: int = 0
    errors: int = 0
    invoices: list[dict[str, Any]] = field(default_factory=list)
    not_sent_reasons: dict[str, int] = field(default_factory=dict)


class Command(BaseCommand):
    help = "Genereer verzamelfacturen voor B2B klanten op basis van facturatiefrequentie"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Log wat er zou gebeuren zonder wijzigingen.",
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

        for tenant in tenants:
            stats = _process_tenant(tenant, dry_run, self)
            summary = (
                f"GENERATE_INVOICES: tenant={tenant.slug} "
                f"created={stats.created} sent={stats.sent} "
                f"not_sent={stats.not_sent} "
                f"skipped={stats.skipped} errors={stats.errors}"
            )
            self.stdout.write(summary)
            logger.info(summary)

            # Automatische incasso: facturen die twee dagen geleden gemaild zijn.
            # Draait in dezelfde 06:00-run, na het maken en versturen, zodat een
            # verse factuur nooit dezelfde ochtend al wordt afgeschreven.
            from payments.services_direct_debit import (
                ChargeStats,
                charge_due_invoices_via_mandate,
            )

            # Vangnet om de tenant-lus heen: struikelt de incasso-stap, dan
            # krijgen de tenants hierna nog gewoon hun facturen. Zelfde patroon
            # als de per-klant-vangnetten verderop in dit bestand.
            try:
                charge_stats = charge_due_invoices_via_mandate(
                    tenant, timezone.localdate(), dry_run=dry_run
                )
            except Exception:
                logger.exception("direct_debit_charge_round_failed", tenant=tenant.slug)
                charge_stats = ChargeStats()
            if not dry_run:
                # Vangnet voor een gemiste webhook: check_pending_payments kijkt
                # alleen naar order-betalingen, dus een afschrijving die blijft
                # hangen zou de factuur onterecht uit de herinneringsladder houden.
                from payments.services_direct_debit import (
                    reverify_pending_mandate_payments,
                )

                try:
                    reverify_pending_mandate_payments(tenant)
                except Exception:
                    logger.exception("direct_debit_reverify_round_failed", tenant=tenant.slug)
                # Zelfde vangnet voor terugstortingen van creditfacturen.
                from orders.services.credit_refund_sync import reverify_open_credit_refunds

                try:
                    reverify_open_credit_refunds(tenant)
                except Exception:
                    logger.exception("credit_refund_reverify_round_failed", tenant=tenant.slug)
            if charge_stats.charged or charge_stats.errors:
                charge_summary = (
                    f"GENERATE_INVOICES_DIRECT_DEBIT: tenant={tenant.slug} "
                    f"charged={charge_stats.charged} "
                    f"charge_errors={charge_stats.errors} dry_run={dry_run}"
                )
                self.stdout.write(charge_summary)
                logger.info(charge_summary)

            # Samenvatting-email en alerts (niet bij dry-run)
            if not dry_run:
                _send_summary_and_alerts(tenant, stats)


def _process_tenant(
    tenant: Tenant,
    dry_run: bool,
    cmd: BaseCommand,
) -> GenerationStats:
    """Process all eligible customers for a single tenant."""
    from accounts.models import CustomerAccount

    stats = GenerationStats()
    today = date.today()

    accounts = CustomerAccount.objects.filter(
        tenant=tenant,
        is_active=True,
        invoice_frequency__in=["weekly", "biweekly", "monthly"],
        next_invoice_date__lte=today,
    ).select_related("customer")

    for account in accounts:
        try:
            _process_account(account, tenant, today, dry_run, stats, cmd)
        except Exception:
            logger.exception(
                "generate_invoices_account_error",
                extra={
                    "tenant": tenant.slug,
                    "customer": str(account.customer),
                    "account_id": account.pk,
                },
            )
            stats.errors += 1

    return stats


def _advance_next_invoice_date(account: Any, tenant: Tenant, today: date) -> date | None:
    """Volgende factuurdatum: tel per interval door vanaf de huidige datum tot > vandaag.

    Volg-mijn-datum: het ritme blijft hangen op de door de bakker gekozen datum
    (niet herrekend op de tenant-factuurdag). Bij een gemiste datum (downtime)
    telt de loop door tot de eerstvolgende datum in de toekomst. Bootstrap:
    zonder huidige datum (eerste keer/legacy) valt 'ie terug op de tenant-
    factuurdag-default.
    """
    from orders.services.invoice_schedule import advance_invoice_date, calculate_next_invoice_date

    if account.next_invoice_date is None:
        return calculate_next_invoice_date(
            account.invoice_frequency, tenant.invoice_day_of_week, from_date=today
        )
    nxt: date | None = account.next_invoice_date
    while nxt is not None and nxt <= today:
        nxt = advance_invoice_date(account.invoice_frequency, nxt)
    return nxt


def _legacy_billable_orders(account: Any, tenant: Tenant, today: date) -> Any:
    """Pre-fix order-selectie: period_start-venster, geen bezorg-orders.

    Tijdelijke terugval achter de ``INVOICE_SELECTION_LEGACY``-kill-switch; samen
    met die vlag te verwijderen na een bewezen prod-run. Houdt de oude logica
    één-op-één zodat een terugval exact het pre-fix-gedrag geeft.
    """
    from orders.models import Order
    from orders.services.invoice_schedule import get_invoice_period_start

    period_start = get_invoice_period_start(
        frequency=account.invoice_frequency,
        invoice_date=today,
        last_invoiced_at=account.last_invoiced_at.date() if account.last_invoiced_at else None,
    )
    return Order.objects.filter(
        customer=account.customer,
        tenant=tenant,
        status="completed",
        payment_method="on_account",
        invoice__isnull=True,
        pickup_date__gte=period_start,
    ).order_by("pickup_date")


def _process_account(
    account: Any,
    tenant: Tenant,
    today: date,
    dry_run: bool,
    stats: GenerationStats,
    cmd: BaseCommand,
) -> None:
    """Process a single customer account: find orders, create invoice."""
    from django.conf import settings

    from orders.models import Order

    if getattr(settings, "INVOICE_SELECTION_LEGACY", False):
        # Kill-switch: terugval op de pre-fix selectie (tijdelijk).
        orders = _legacy_billable_orders(account, tenant, today)
    else:
        # Single source: bezorg-orders (pickup_date=None) en orders ouder dan elk
        # venster tellen mee; geen period_start-drop meer (zie billable()).
        orders = Order.objects.billable(tenant, customer=account.customer)

    if not orders.exists():
        # Geen te factureren orders — verschuif next_invoice_date (volg-mijn-datum)
        account.next_invoice_date = _advance_next_invoice_date(account, tenant, today)
        account.save(update_fields=["next_invoice_date", "updated_at"])
        stats.skipped += 1
        cmd.stdout.write(f"  SKIP {account.customer} — geen te factureren orders")
        return

    order_list = list(orders)
    total = sum(o.total for o in order_list if o.total)

    if dry_run:
        cmd.stdout.write(
            f"  [DRY RUN] Zou factuur aanmaken voor {account.customer}: "
            f"{len(order_list)} orders, EUR {total:.2f}"
        )
        return

    # Maak factuur aan via de verzamelfactuur-laag (vangnet: orders moeten billable zijn)
    from orders.services.invoice_service import create_collected_invoice

    invoice = create_collected_invoice(order_list, tenant)

    # Beslis + respecteer de uitkomst (B1: alleen écht verstuurd telt als sent)
    _apply_send_decision(invoice, account, tenant, stats)

    # Track voor samenvatting
    stats.invoices.append(
        {
            "invoice_number": invoice.invoice_number,
            "customer_name": str(account.customer),
            "total_incl_vat": str(invoice.total_incl_vat),
            "order_count": len(order_list),
        }
    )

    # Update account
    account.last_invoiced_at = timezone.now()
    account.next_invoice_date = _advance_next_invoice_date(account, tenant, today)
    account.save(update_fields=["last_invoiced_at", "next_invoice_date", "updated_at"])

    cmd.stdout.write(
        f"  {invoice.invoice_number} — {account.customer} — "
        f"{len(order_list)} orders — EUR {invoice.total_incl_vat}"
    )


def _record_not_sent(stats: GenerationStats, reason: str) -> None:
    """Tel een niet-verstuurde factuur met reden (voedt de melding-per-run)."""
    stats.not_sent += 1
    stats.not_sent_reasons[reason] = stats.not_sent_reasons.get(reason, 0) + 1


def _apply_send_decision(
    invoice: Any,
    account: Any,
    tenant: Tenant,
    stats: GenerationStats,
) -> None:
    """Verstuur of laat als concept, op basis van ``should_auto_send``.

    Respecteert de uitkomst: ``stats.sent`` hoogt alleen op als ``send_invoice_email``
    True teruggaf. Een gewenste maar mislukte/onmogelijke verzending telt als
    ``not_sent`` met reden; een bewuste concept-keuze (tenant/klant stuurt niet
    automatisch) telt als ``created``.
    """
    from orders.services.invoice_autosend import SendDecision, should_auto_send

    decision = should_auto_send(invoice, account, tenant)
    if decision is SendDecision.OK:
        from orders.services.invoice_email import enqueue_invoice_email

        # Oplopende spreiding per run (gecapt): de queue paced verder via rate-limit.
        countdown = min(stats.sent, _BATCH_SPREAD_MAX_BUCKETS) * _BATCH_SPREAD_STEP_SEC
        if enqueue_invoice_email(invoice, countdown=countdown):
            stats.sent += 1
        else:
            _record_not_sent(stats, "mail mislukt")
    elif decision is SendDecision.NO_EMAIL:
        _record_not_sent(stats, "geen e-mailadres")
    else:  # TENANT_OFF / CUSTOMER_OFF -> bewust concept
        stats.created += 1


def _alert_not_sent(tenant: Tenant, stats: GenerationStats) -> None:
    """Eén melding per run voor facturen die niet automatisch verstuurd konden worden."""
    from alerts.services import AlertService

    count = stats.not_sent
    reasons = ", ".join(f"{label} ({n})" for label, n in stats.not_sent_reasons.items())
    title = (
        "1 factuur niet automatisch verstuurd"
        if count == 1
        else f"{count} facturen niet automatisch verstuurd"
    )
    reden_label = "Reden" if len(stats.not_sent_reasons) == 1 else "Redenen"
    message = f"{reden_label}: {reasons}. Verstuur ze handmatig via het facturenoverzicht."
    AlertService.create(
        tenant=tenant,
        alert_type="invoice_not_sent",
        title=title,
        message=message,
        link="/orders/facturen/",
    )


def _send_summary_and_alerts(tenant: Tenant, stats: GenerationStats) -> None:
    """Send summary email and create alerts for draft invoices."""
    # Alert bij draft facturen
    if stats.created > 0:
        from alerts.services import AlertService

        count = stats.created
        title = f"{count} factuur{'facturen' if count > 1 else ''} klaar om te versturen"
        if count > 1:
            title = f"{count} facturen klaar om te versturen"
        else:
            title = "1 factuur klaar om te versturen"
        message = f"Er {'zijn' if count > 1 else 'is'} {count} {'conceptfacturen' if count > 1 else 'conceptfactuur'} aangemaakt."
        AlertService.create(
            tenant=tenant,
            alert_type="invoice_drafts",
            title=title,
            message=message,
            link="/orders/facturen/",
        )

    # Melding-per-run: facturen die niet automatisch verstuurd konden worden (B1)
    if stats.not_sent > 0:
        _alert_not_sent(tenant, stats)

    # Samenvatting-email, ook met mislukte terugstortingen van creditfacturen: die
    # blijven elke dag in de mail staan tot de bakker ze heeft afgehandeld.
    from orders.services.credit_refund_sync import failed_credit_refunds

    failed_refunds = failed_credit_refunds(tenant)
    if stats.created > 0 or stats.sent > 0 or stats.errors > 0 or failed_refunds:
        from orders.services.invoice_email import send_invoice_generation_summary

        try:
            send_invoice_generation_summary(tenant, stats, credit_refund_failures=failed_refunds)
        except Exception:
            logger.exception(
                "generate_invoices_summary_email_failed",
                extra={"tenant": tenant.slug},
            )
