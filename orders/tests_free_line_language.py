"""Vrije regels en persoonlijke tekst blijven letterlijk (COMMIT_54).

Een vrije regel heeft geen productbron: de omschrijving wordt nooit vertaald en krijgt de
status `literal` met herkomst `free_line`. Persoonlijke tekst op een product (taarttekst)
blijft exact zoals ingevoerd, los van de taal van scherm of medewerker. Bedragen veranderen
niet door de taal.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.models.language_snapshot import (
    LITERAL_FREE_LINE,
    SNAPSHOT_LITERAL,
    SNAPSHOT_RECORDED,
    TextSnapshotError,
)
from orders.services.order_edit import OrderEditService
from products.models import Product, ProductPrice

TAARTTEKST = "Gefeliciteerd Anna! 🎂"
OMSCHRIJVING = "Verjaardagstaart met vers fruit"


class FreeLineLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.taart = Product.objects.create(
            tenant=self.tenant,
            name="Slagroomtaart",
            sku="TA-1",
            is_active=True,
            allows_custom_text=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.taart, category=self.price_category, price=Decimal("24.00")
        )

    def order(self, language: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal("0.00"),
            language=language,
        )

    def fill(self, order: Order) -> None:
        service = OrderEditService()
        # Een Duitstalige medewerker voert in; de tekst blijft wat er getypt is.
        with translation.override("de"):
            service.add_order_line(order, self.taart.pk, 1, custom_text=TAARTTEKST)
            service.add_free_order_line(
                order,
                free_amount=Decimal("5.00"),
                vat_category_id=self.vat_laag.pk,
                description=OMSCHRIJVING,
            )
        order.refresh_from_db()

    def test_free_description_and_personal_text_stay_literal(self) -> None:
        french = self.order("fr")
        self.fill(french)
        vrij = french.lines.get(product__isnull=True)
        self.assertEqual(vrij.line_description, OMSCHRIJVING)
        self.assertEqual(vrij.text_snapshot_status, SNAPSHOT_LITERAL)
        self.assertEqual(vrij.text_snapshot, LITERAL_FREE_LINE)
        taart = french.lines.get(product=self.taart)
        self.assertEqual(taart.custom_text, TAARTTEKST)
        self.assertEqual(taart.text_snapshot_status, SNAPSHOT_RECORDED)
        self.assertNotIn(TAARTTEKST, str(taart.text_snapshot))

    def test_amounts_do_not_depend_on_language(self) -> None:
        french, dutch = self.order("fr"), self.order("nl")
        self.fill(french)
        self.fill(dutch)

        def bedragen(order: Order) -> list[tuple[object, ...]]:
            return list(
                order.lines.order_by("pk").values_list(
                    "quantity", "unit_price", "total_price", "total_tax", "tax_rate"
                )
            )

        self.assertEqual(bedragen(french), bedragen(dutch))
        self.assertEqual(french.total, dutch.total)

    def test_literal_status_refuses_a_product_or_another_shape(self) -> None:
        order = self.order("fr")
        self.fill(order)
        vrij = order.lines.get(product__isnull=True)
        vrij.text_snapshot = {"origin": "free_line", "language": "fr"}
        with self.assertRaises(TextSnapshotError):
            vrij.save()
        taart = OrderLine.objects.get(order=order, product=self.taart)
        taart.text_snapshot = dict(LITERAL_FREE_LINE)
        taart.text_snapshot_status = SNAPSHOT_LITERAL
        with self.assertRaises(TextSnapshotError):
            taart.save()
