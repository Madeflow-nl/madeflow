"""Foutteksten van de factuurdienst en het over-aantal in vier talen (BO02T104)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import override

from core.test_base import TwoTenantTestCase
from kassa.services.factuur import stuur_factuur
from kassa.services.leftover import set_leftover
from orders.models import Order
from products.models import Product

TALEN = ("nl", "en", "de", "fr")


class FactuurFoutenTaalTests(TwoTenantTestCase):
    def _order(self, **extra: Any) -> Order:
        waarden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "counter",
            "status": "completed",
            "order_date": timezone.now(),
            "total": Decimal("5.00"),
        }
        waarden.update(extra)
        return Order.objects.create(**waarden)

    def controleer(self, aanroep: Callable[[], Any], verwacht: tuple[str, str, str, str]) -> None:
        for taal, tekst in zip(TALEN, verwacht, strict=True):
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(ValueError) as ctx:
                    aanroep()
                self.assertEqual(str(ctx.exception), tekst)

    def _stuur(self, order_id: int, email: str = "a@example.com", naam: str = "Jan") -> Any:
        return lambda: stuur_factuur(tenant=self.tenant, order_id=order_id, email=email, naam=naam)

    def test_factuurfouten(self) -> None:
        open_order = self._order(status="processing")
        gesplitst = self._order(is_split_parent=True)
        compleet = self._order()
        self.controleer(
            self._stuur(0),
            (
                "Bestelling niet gevonden.",
                "Order not found.",
                "Bestellung nicht gefunden.",
                "Commande introuvable.",
            ),
        )
        self.controleer(
            self._stuur(open_order.pk),
            (
                "Alleen een afgeronde bestelling krijgt een factuur.",
                "Only a completed order gets an invoice.",
                "Nur eine abgeschlossene Bestellung erhält eine Rechnung.",
                "Seule une commande terminée donne lieu à une facture.",
            ),
        )
        self.controleer(
            self._stuur(gesplitst.pk),
            (
                "Factureer de deelbestellingen, niet de gesplitste bestelling.",
                "Invoice the part orders, not the split order.",
                "Stelle die Teilbestellungen in Rechnung, nicht die geteilte Bestellung.",
                "Facturez les sous-commandes, pas la commande scindée.",
            ),
        )
        self.controleer(
            self._stuur(compleet.pk, email="geen-adres"),
            (
                "Geen geldig e-mailadres.",
                "No valid email address.",
                "Keine gültige E-Mail-Adresse.",
                "Adresse e-mail non valide.",
            ),
        )
        self.controleer(
            self._stuur(compleet.pk, naam=""),
            (
                "Naam of bedrijf is verplicht.",
                "Name or company is required.",
                "Name oder Firma ist erforderlich.",
                "Le nom ou l’entreprise est obligatoire.",
            ),
        )

    def test_overaantal_fouten(self) -> None:
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Anders",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        eigen = Product.objects.create(
            tenant=self.tenant, name="Eigen", is_active=True, vat_category=self.vat_laag
        )
        self.controleer(
            lambda: set_leftover(tenant=self.tenant, product=vreemd, aantal_over=1, actor=None),
            (
                "Product hoort niet bij deze bakkerij.",
                "The product does not belong to this bakery.",
                "Das Produkt gehört nicht zu dieser Bäckerei.",
                "Ce produit n’appartient pas à cette boulangerie.",
            ),
        )
        self.controleer(
            lambda: set_leftover(tenant=self.tenant, product=eigen, aantal_over=-1, actor=None),
            (
                "Over-aantal kan niet negatief zijn.",
                "The leftover quantity cannot be negative.",
                "Die Restmenge darf nicht negativ sein.",
                "La quantité restante ne peut pas être négative.",
            ),
        )
