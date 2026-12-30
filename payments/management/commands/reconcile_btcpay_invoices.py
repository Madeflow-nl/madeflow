"""Reconciliatie-vangnet voor gemiste BTCPay-webhooks (COMMIT_6).

Loopt periodiek (cron) over pending bitcoin-Payments die oud genoeg zijn om
een gemiste webhook te vermoeden, en haalt per stuk de invoice server-side op
via HETZELFDE settle-pad als de webhook (``process_btcpay_invoice``): geen
tweede waarheid, dezelfde idempotentie- en fail-closed-regels. Een tenant
zonder (complete) config of een onbereikbare node slaat het item over met een
log; andere tenants worden gewoon verwerkt.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from alerts.services import AlertService
from core.logging import get_logger
from core.models import Tenant
from orders.services.counter_bitcoin_payment import RATE_KEY
from payments.models import Payment
from payments.payment_target import payment_tenant
from payments.services_btcpay import (
    BITCOIN_METHOD,
    BtcpayError,
    BtcpayService,
    process_btcpay_invoice,
)

logger = get_logger(__name__)

#: Pas reconciliën als de webhook redelijkerwijs gemist is; een verse invoice
#: krijgt eerst de kans om via de webhook te settelen.
DEFAULT_MIN_AGE_MINUTES = 30


class Command(BaseCommand):
    help = "Reconcilieer pending bitcoin-betalingen waarvan de BTCPay-webhook gemist kan zijn"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--min-age-minutes",
            type=int,
            default=DEFAULT_MIN_AGE_MINUTES,
            help="Alleen payments ouder dan dit aantal minuten (default 30).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        min_age: int = options["min_age_minutes"]
        cutoff = timezone.now() - timedelta(minutes=min_age)
        pending = (
            Payment.objects.filter(
                method=BITCOIN_METHOD,
                status="pending",
                created_at__lte=cutoff,
                btcpay_invoice_id__isnull=False,
            )
            .exclude(btcpay_invoice_id="")
            .select_related("order__tenant", "invoice__tenant")
            .order_by("created_at")
        )

        processed = 0
        skipped = 0
        for payment in pending:
            invoice_id = str(payment.btcpay_invoice_id)
            try:
                process_btcpay_invoice(invoice_id)
                processed += 1
            except ImproperlyConfigured:
                # Koppeling inmiddels verwijderd: item overslaan, niet crashen.
                skipped += 1
                logger.warning(
                    "btcpay_reconcile_skipped_no_config",
                    invoice_id=invoice_id,
                    tenant=payment_tenant(payment).pk,
                )
            except BtcpayError:
                # Node (tijdelijk) onbereikbaar: volgende run probeert opnieuw.
                skipped += 1
                logger.warning("btcpay_reconcile_node_unreachable", invoice_id=invoice_id)
            except Payment.DoesNotExist:
                skipped += 1
                logger.warning("btcpay_reconcile_payment_gone", invoice_id=invoice_id)

        self.stdout.write(f"BTCPay-reconciliatie: {processed} verwerkt, {skipped} overgeslagen.")
        self._sweep_node_state()

    def _sweep_node_state(self) -> None:
        """Voed de twee bitcoin-alerts per tenant: node bereikbaar, en ruimte over.

        Alleen tenants met de feature gate aan én een complete koppeling: zonder
        koppeling is er geen uitval te melden (de checkout biedt bitcoin dan
        sowieso niet aan). Per tenant fail-safe: een fout bij de één blokkeert
        de sweep voor de rest niet.

        De ontvangstruimte vraagt om de aparte node-sleutel; zonder die sleutel
        levert de meting ``None`` en gebeurt er niets. Zo blijft de waarschuwing
        een opt-in.
        """
        for tenant in Tenant.objects.filter(bitcoin_enabled=True):
            settings_obj = getattr(tenant, "payment_settings", None)
            if settings_obj is None or not settings_obj.btcpay_configured:
                continue
            try:
                service = BtcpayService(tenant)
                node_ok = service.health_ok()
                AlertService.create_or_update_bitcoin_node_alert(tenant, node_ok=node_ok)
                AlertService.create_or_update_bitcoin_inbound_alert(
                    tenant, remaining_eur=_remaining_inbound_eur(tenant, service)
                )
            except Exception:
                logger.exception("btcpay_health_sweep_failed", tenant=tenant.pk)


def _remaining_inbound_eur(tenant: Tenant, service: BtcpayService) -> Decimal | None:
    """Resterende Lightning-ontvangstruimte in euro, of None als die niet te bepalen is.

    Twee dingen kunnen ontbreken en allebei betekenen "geen melding": de meting
    zelf (geen node-sleutel of geen rechten) en de koers. De koers komt uit de
    laatste bitcoin-betaling waarbij BTCPay hem meegaf; die bewaren we bij het
    aanmaken van de invoice, omdat hij later nergens meer op te halen is.
    """
    sats = service.lightning_inbound_sats()
    if sats is None:
        return None

    # Vastleggen voor de kassa: die moet bij het afrekenen weten of er nog ruimte
    # is, en mag daarvoor de node niet bevragen.
    settings_obj = tenant.payment_settings
    settings_obj.btcpay_inbound_sats = sats
    settings_obj.btcpay_inbound_checked_at = timezone.now()
    settings_obj.save(
        update_fields=["btcpay_inbound_sats", "btcpay_inbound_checked_at", "updated_at"]
    )

    payment = (
        Payment.objects.filter(
            method=BITCOIN_METHOD, order__tenant=tenant, metadata__has_key=RATE_KEY
        )
        .order_by("-created_at")
        .first()
    )
    if payment is None:
        return None
    try:
        rate = Decimal(str((payment.metadata or {}).get(RATE_KEY)))
    except (ArithmeticError, ValueError, TypeError):
        return None
    if rate <= 0:
        return None
    return (Decimal(sats) / Decimal(100_000_000)) * rate
