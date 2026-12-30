"""Eenmalig herstel na de chargeback-bug van 6 okt 2026.

Haalt elke opgegeven betaling vers bij Mollie op en laat
``repair_false_chargeback`` beslissen; zonder ``--uitvoeren`` is het een
droogloop die alleen meldt wat er zou gebeuren.

    python manage.py herstel_valse_terugboeking --tenant mijn-bakkerij tr_abc tr_def
    python manage.py herstel_valse_terugboeking --tenant mijn-bakkerij tr_abc tr_def --uitvoeren
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from payments.models import Payment
from payments.services import PaymentService
from payments.services_direct_debit_repair import repair_false_chargeback


class Command(BaseCommand):
    help = "Zet onterecht teruggeboekte incasso's terug op betaald (droogloop zonder --uitvoeren)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant", required=True, help="Slug van de tenant, bv. mijn-bakkerij."
        )
        parser.add_argument("mollie_payment_ids", nargs="+", help="Mollie-id's (tr_...).")
        parser.add_argument(
            "--uitvoeren",
            action="store_true",
            help="Echt schrijven; zonder deze vlag wordt er niets gewijzigd.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            tenant = Tenant.objects.get(slug=options["tenant"])
        except Tenant.DoesNotExist as exc:
            raise CommandError(f"Tenant {options['tenant']} bestaat niet.") from exc
        dry_run = not options["uitvoeren"]
        client = PaymentService(tenant=tenant).client

        for mollie_id in options["mollie_payment_ids"]:
            payment = (
                Payment.objects.filter(mollie_payment_id=mollie_id, invoice__tenant=tenant)
                .select_related("invoice")
                .first()
            )
            if payment is None:
                self.stdout.write(f"{mollie_id}: geen incasso-betaling van {tenant.slug}")
                continue
            uitkomst = repair_false_chargeback(
                payment, client.payments.get(mollie_id), dry_run=dry_run
            )
            assert payment.invoice is not None
            self.stdout.write(f"{mollie_id} ({payment.invoice.invoice_number}): {uitkomst}")

        if dry_run:
            self.stdout.write(
                "Droogloop: er is niets gewijzigd. Draai met --uitvoeren om te herstellen."
            )
