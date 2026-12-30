"""Keuzes op productie- en klantbon (PLAN_KEUZELIJSTEN COMMIT_29, ADR-0025)."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.services import escpos
from kassa.services.printopdracht import _bonregel, _klantbon_inhoud
from orders.models import Order, OrderLine
from orders.services.receipt import build_receipt_context
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption


class KeuzesOpBonnenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(tenant=self.tenant, name="IJs 2 bollen")
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken A")
        self.bar = Keuzelijst.objects.create(tenant=self.tenant, naam="Alleen bar")
        self.pistache = ProductOption.objects.create(lijst=self.smaken, name="Pistache")
        self.zonder = ProductOption.objects.create(lijst=self.bar, name="Zonder slagroom")
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.ijs, lijst=self.smaken, max=2, herhaling_mag=True
        )
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.ijs, lijst=self.bar, op_klantbon=False
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("6.00"),
            total_tax=Decimal("0.50"),
            idempotency_key=uuid4(),
        )
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=self.ijs,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.50"),
            total_tax=Decimal("0.50"),
            tax_rate=Decimal("0.0900"),
            selected_options=[
                {
                    "id": str(self.pistache.pk),
                    "name": "Pistache",
                    "price": "0.50",
                    "price_incl": "0.55",
                    "lijst_id": self.smaken.pk,
                    "aantal": 2,
                },
                {
                    "id": str(self.zonder.pk),
                    "name": "Zonder slagroom",
                    "price": "0.00",
                    "lijst_id": self.bar.pk,
                    "aantal": 1,
                },
            ],
        )

    def test_productiebon_met_aantal_en_zonder(self) -> None:
        bon = _bonregel(self.regel)
        self.assertEqual(bon.opties, ("Pistache 2x",))
        self.assertEqual(bon.zonder, ("slagroom",))

    def test_klantbon_alleen_keuzes_voor_de_klant_met_meerprijs(self) -> None:
        [regel] = build_receipt_context(self.order)["lines"]
        self.assertEqual(regel["keuzes"], [{"tekst": "Pistache 2x", "bedrag": "1,10"}])
        bon = _klantbon_inhoud(self.order)
        self.assertEqual(bon.regels[0].keuzes, (("Pistache 2x", "1,10"),))
        tekst = escpos.klantbon(bon, escpos.Profiel()).decode("cp858", "ignore")
        self.assertIn("Pistache 2x", tekst)
        self.assertIn("+1,10", tekst)
        self.assertNotIn("slagroom", tekst.lower())

    def test_oude_regel_zonder_lijst_komt_op_de_klantbon(self) -> None:
        self.regel.selected_options = [{"id": "1", "name": "Gesneden", "price": "0.00"}]
        self.regel.save()
        [regel] = build_receipt_context(self.order)["lines"]
        self.assertEqual(regel["keuzes"], [{"tekst": "Gesneden", "bedrag": ""}])
