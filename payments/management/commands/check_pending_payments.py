"""Management command to check pending payments at Mollie API."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger
from payments.models import Payment
from payments.payment_target import payment_tenant
from payments.pin_attempt_log import SOURCE_CLEANUP
from payments.services import PaymentService
from payments.services_terminal import close_expired_pos_payment

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Check pending payments at Mollie API (fallback for missed webhooks)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--max",
            type=int,
            default=50,
            help="Maximum number of payments to check (default: 50)",
        )
        parser.add_argument(
            "--minutes",
            type=int,
            default=15,
            help="Minimum age in minutes for payments to check (default: 15)",
        )

    def _close_orphan_pos_payments(self, cutoff_time: datetime) -> None:
        """Sluit pin-betalingen die bij een dode bestelling horen lokaal af.

        Een verlaten pinopdracht blijft bij Mollie eeuwig op ``open`` staan (die
        annuleert een terminal-betaling niet zelf, en via de API is hij niet te
        annuleren). Navragen levert dus elke ronde weer ``pending`` op, en zo blijft
        het record voor altijd hangen: het vertroebelt elke telling en kan de
        dubbele-pin-grendel onterecht laten afgaan (``create_pos_payment``).

        Hoort de betaling bij een order die niet meer leeft (geannuleerd of mislukt),
        dan is er niets meer af te ronden en sluiten we het record LOKAAL. Nooit een
        ``paid`` betaling (``cancel_orphan_pos_payments`` filtert strikt op pending),
        en nooit bij een levende order: daar mag de kassier de pin nog afronden.

        Een betaling op een order die wél doorleeft valt hier dus buiten; die wordt in de
        hoofdlus opgeruimd zodra Mollie's vervaltijd voorbij is
        (``close_expired_pos_payment``). Zonder dat tweede pad blijft een afhaalorder, die
        altijd op ``ready_pickup`` staat, met een dode pinpoging zitten.
        """
        from orders.models import Order
        from payments.services_terminal import POS_METHOD, cancel_orphan_pos_payments

        verweesd = (
            Order.objects.filter(
                status__in=("cancelled", "failed"),
                payments__method=POS_METHOD,
                payments__status="pending",
                payments__created_at__lt=cutoff_time,
            )
            .distinct()
            .select_related("tenant")
        )

        opgeruimd = 0
        for order in verweesd:
            opgeruimd += cancel_orphan_pos_payments(order)

        if opgeruimd:
            self.stdout.write(
                self.style.SUCCESS(
                    f"{opgeruimd} verweesde pinbetaling(en) lokaal afgesloten "
                    "(order geannuleerd of mislukt)"
                )
            )
            logger.info("orphan_pos_payments_closed", count=opgeruimd)

    def _refresh_ccv_payments(self, cutoff_time: datetime, max_payments: int) -> None:
        """CCV's eigen tak: hangende pins opnieuw lezen en laten landen (ADR-0020 regel 7).

        Een fout hier mag de Mollie-tak hieronder nooit tegenhouden.
        """
        from payments.ccv_cleanup import refresh_pending_ccv_payments

        try:
            result = refresh_pending_ccv_payments(older_than=cutoff_time, limit=max_payments)
        except Exception:
            logger.exception("ccv_cleanup_round_failed")
            self.stdout.write(self.style.ERROR("CCV: ronde mislukt, zie de log"))
            return
        if result.checked:
            self.stdout.write(
                f"CCV: {result.checked} checked, {result.landed} updated, "
                f"{result.skipped} overgeslagen, {result.errors} errors"
            )

    def _refresh_pinvandaag_payments(self, cutoff_time: datetime, max_payments: int) -> None:
        """Pin Vandaag's eigen tak (ADR-0020 regel 7); de callback komt maar één keer.

        Een fout hier mag de andere takken nooit tegenhouden.
        """
        from payments.pinvandaag_cleanup import refresh_pending_pinvandaag_payments

        try:
            result = refresh_pending_pinvandaag_payments(older_than=cutoff_time, limit=max_payments)
        except Exception:
            logger.exception("pinvandaag_cleanup_round_failed")
            self.stdout.write(self.style.ERROR("Pin Vandaag: ronde mislukt, zie de log"))
            return
        if result.checked:
            self.stdout.write(
                f"Pin Vandaag: {result.checked} checked, {result.landed} updated, "
                f"{result.adopted} geadopteerd, {result.skipped} overgeslagen, "
                f"{result.errors} errors"
            )

    def handle(self, *args: Any, **options: Any) -> None:
        max_payments = options["max"]
        min_age_minutes = options["minutes"]

        cutoff_time = timezone.now() - timedelta(minutes=min_age_minutes)

        self._close_orphan_pos_payments(cutoff_time)
        self._refresh_ccv_payments(cutoff_time, max_payments)
        self._refresh_pinvandaag_payments(cutoff_time, max_payments)

        # Find pending payments older than cutoff with a mollie_payment_id.
        # Demo-tenants en tenants zonder eigen Mollie-key vallen eruit: PaymentService
        # weigert daar terecht te construeren (geen globale fallback), en zonder deze
        # filter zou elke run daar een ImproperlyConfigured-fout op loggen zodra dit
        # commando in de cron staat.
        pending_payments = (
            Payment.objects.filter(
                status="pending",
                mollie_payment_id__isnull=False,
                created_at__lt=cutoff_time,
                order__tenant__is_demo=False,
            )
            .exclude(order__tenant__mollie_api_key="")
            .select_related("order__tenant")
            .order_by("created_at")[:max_payments]
        )

        total_count = pending_payments.count()
        if total_count == 0:
            self.stdout.write("No pending payments to check")
            return

        self.stdout.write(f"Checking {total_count} pending payment(s)...")

        updated_count = 0
        error_count = 0
        expired_count = 0

        for payment in pending_payments:
            old_status = payment.status
            mollie_id = payment.mollie_payment_id

            try:
                if not mollie_id:
                    continue
                # De bron gaat mee bij het aanmaken: komt de webhook niet en haalt deze taak
                # de betaling op, dan staat dat zo in het logboek van de pinpoging.
                service = PaymentService(tenant=payment_tenant(payment), pin_source=SOURCE_CLEANUP)
                updated_payment = service.process_webhook(mollie_id)
                new_status = updated_payment.status

                # Staat de betaling na het navragen nog steeds open, dan kan het een
                # pinopdracht zijn die de terminal nooit bereikte. Voorbij Mollie's
                # vervaltijd valt daar niets meer op te innen; anders blijft hij eeuwig
                # hangen op een bestelling die gewoon doorleeft.
                if new_status == "pending" and close_expired_pos_payment(service, updated_payment):
                    expired_count += 1
                    new_status = updated_payment.status
                    self.stdout.write(
                        self.style.SUCCESS(f"  {mollie_id}: verlopen pinopdracht lokaal afgesloten")
                    )
                elif old_status != new_status:
                    updated_count += 1
                    self.stdout.write(
                        self.style.SUCCESS(f"  {mollie_id}: {old_status} -> {new_status}")
                    )
                else:
                    self.stdout.write(f"  {mollie_id}: still {new_status}")

            except Exception as e:
                error_count += 1
                logger.error(
                    f"Error checking payment {mollie_id}: {str(e)}",
                    exc_info=True,
                )
                self.stdout.write(self.style.ERROR(f"  {mollie_id}: ERROR - {e}"))

        # Summary
        self.stdout.write("")
        self.stdout.write(
            f"Done: {total_count} checked, {updated_count} updated, "
            f"{expired_count} verlopen pinopdracht(en) afgesloten, {error_count} errors"
        )
