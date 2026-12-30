"""Eenmalige aanvullende factuur voor één bestelling (docs/features/aanvullende-factuur.md).

Voor bijbestellingen van vóór de automatische aanvulling (KRS-2026-3007, dec 2026).
Standaard een proefrun die toont wat er op de factuur komt; ``--uitvoeren`` maakt hem,
``--mail`` stuurt hem daarna naar de klant (alleen samen met ``--uitvoeren``).

    manage.py aanvullende_factuur <bestelnummer> --tenant <slug>
    manage.py aanvullende_factuur <bestelnummer> --tenant <slug> --uitvoeren [--mail]
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.exceptions import InvoiceValidationError


class Command(BaseCommand):
    help = (
        "Aanvullende factuur voor wat na de factuur bij een bestelling kwam (proefrun standaard)."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("bestelnummer", help="Bestelnummer, bijvoorbeeld KRS-2026-0001")
        parser.add_argument("--tenant", required=True, help="Tenant-slug")
        parser.add_argument("--uitvoeren", action="store_true", help="Factuur echt maken")
        parser.add_argument("--mail", action="store_true", help="Na maken naar de klant mailen")

    def handle(self, *args: Any, **options: Any) -> None:
        from core.models import Tenant
        from orders.models import Order
        from orders.services.aanvullende_factuur import (
            maak_aanvullende_factuur,
            te_factureren_verschil,
            verstuur_en_boek,
            vrij_bedrag,
        )

        if options["mail"] and not options["uitvoeren"]:
            raise CommandError("--mail kan alleen samen met --uitvoeren.")
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Onbekende tenant: {options['tenant']}")
        order = (
            Order.objects.filter(tenant=tenant, order_number=options["bestelnummer"])
            .select_related("invoice")
            .first()
        )
        if order is None:
            raise CommandError(f"Onbekende bestelling: {options['bestelnummer']}")
        if order.invoice is None:
            raise CommandError(f"{order.order_number} heeft geen factuur.")
        try:
            verschil = te_factureren_verschil(order)
        except InvoiceValidationError as exc:
            raise CommandError(str(exc)) from exc
        if verschil is None:
            self.stdout.write(f"{order.order_number}: niets bij besteld na {order.invoice}.")
            return

        self.stdout.write(
            f"Aanvulling op {verschil.origineel.invoice_number} ({order.order_number}):"
        )
        for regel in verschil.regels:
            incl = float(regel["line_total"]) + float(regel["line_tax"])
            self.stdout.write(f"  {regel['quantity']} x {regel['product_name']}  {incl:.2f}")
        vrij = vrij_bedrag(order, verschil.origineel)
        self.stdout.write(f"Geld binnen dat nog op geen factuur staat: {vrij:.2f}")

        if not options["uitvoeren"]:
            self.stdout.write(
                "Proefrun: niets gemaakt. Gebruik --uitvoeren om de factuur te maken."
            )
            return
        try:
            factuur = maak_aanvullende_factuur(order)
        except InvoiceValidationError as exc:
            raise CommandError(str(exc)) from exc
        if factuur is None:
            self.stdout.write("Niets gemaakt: het verschil is intussen al gefactureerd.")
            return
        status = "betaald" if factuur.is_paid else "open"
        self.stdout.write(
            f"Gemaakt: {factuur.invoice_number}, {factuur.total_incl_vat:.2f}, {status}."
        )
        if options["mail"]:
            verstuur_en_boek(factuur)
            self.stdout.write("Gemaild (of, zonder e-mailadres, alleen naar de boekhouding).")
        else:
            from orders.services.accounting_sync import sync_or_queue_invoice

            sync_or_queue_invoice(factuur)
            self.stdout.write("Niet gemaild, wel naar de boekhouding. Mailen kan vanaf de factuur.")
