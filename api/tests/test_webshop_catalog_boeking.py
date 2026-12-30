"""Een boeking staat in het assortiment altijd in kleur (docs/features/boeking-product.md).

``/api/products/?date=...`` geeft een boeking altijd ``is_available: true`` en geen
cap-info: de dag kiest de klant bij het afrekenen. De server blijft de muur bij het
plaatsen (``is_available_on`` en de capaciteit), zie de laatste twee tests.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.serializers.webshop_catalog import ProductSerializer
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductPrice

WOENSDAG = date(2026, 5, 13)
ZONDAG = date(2026, 5, 10)


@override_settings(RATELIMIT_ENABLE=False)
class CatalogusBoekingTests(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 5, 6, 9, 0, 0)  # woensdag

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.workshop = self._product("Workshop", is_boeking=True)
        self.brood = self._product("Zondagsbrood", is_boeking=False)

    def _product(self, name: str, *, is_boeking: bool) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            is_active=True,
            is_boeking=is_boeking,
            available_days=[7],
            daily_capacity=1,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("95.00")
        )
        return product

    def _boek(self, product: Product, dag: date) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=dag,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("95.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("95.00"),
            total_price=Decimal("95.00"),
            total_tax=Decimal("7.84"),
            tax_rate=Decimal("0.0900"),
        )

    def _lijst(self, dag: date) -> dict[int, dict[str, Any]]:
        resp = self.api.get("/api/products/", {"date": dag.isoformat()})
        self.assertEqual(resp.status_code, 200)
        return {p["id"]: p for p in resp.json()}

    def test_boeking_op_een_woensdag_is_beschikbaar(self) -> None:
        workshop = self._lijst(WOENSDAG)[self.workshop.pk]
        self.assertIs(workshop["is_available"], True)
        self.assertIsNone(workshop["availability"])

    def test_gewoon_product_op_een_woensdag_blijft_grijs(self) -> None:
        self.assertIs(self._lijst(WOENSDAG)[self.brood.pk]["is_available"], False)

    def test_boeking_op_een_volle_zondag_niet_uitverkocht(self) -> None:
        self._boek(self.workshop, ZONDAG)
        workshop = self._lijst(ZONDAG)[self.workshop.pk]
        self.assertIs(workshop["is_available"], True)
        self.assertIsNone(workshop["availability"])

    def test_gewoon_product_op_een_volle_zondag_uitverkocht(self) -> None:
        self._boek(self.brood, ZONDAG)
        brood = self._lijst(ZONDAG)[self.brood.pk]
        self.assertIs(brood["availability"]["sold_out"], True)

    def test_verberg_als_uitverkocht_verbergt_een_boeking_niet(self) -> None:
        for product in (self.workshop, self.brood):
            product.hide_when_sold_out = True
            product.save(update_fields=["hide_when_sold_out"])
            self._boek(product, ZONDAG)
        lijst = self._lijst(ZONDAG)
        self.assertIn(self.workshop.pk, lijst)
        self.assertNotIn(self.brood.pk, lijst)

    def test_variant_van_een_boeking_volgt_de_parent(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant, name="Workshop duo", is_active=True, parent=self.workshop
        )
        data = ProductSerializer(variant, context={"date": WOENSDAG}).data
        self.assertIs(data["is_available"], True)
        self.assertIsNone(data["availability"])

    def test_boeking_van_een_andere_tenant_staat_er_niet_in(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-catalogus-boeking")
        vreemd = Product.objects.create(
            tenant=other, name="Vreemde workshop", is_active=True, is_boeking=True
        )
        self.assertNotIn(vreemd.pk, self._lijst(WOENSDAG))

    def _plaats(self, dag: date) -> None:
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Werkplaats", type="shop", is_active=True
        )
        create_order(
            customer=Customer.objects.create(
                tenant=self.tenant, name="Paul", email="p@example.com"
            ),
            lines=[OrderLineInput(product_id=self.workshop.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="mollie",
            pickup_date=dag,
            pickup_location=locatie,
            tenant=self.tenant,
        )

    def test_muur_workshop_op_een_woensdag_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            self._plaats(WOENSDAG)

    def test_muur_workshop_op_een_volle_zondag_geweigerd(self) -> None:
        self._boek(self.workshop, ZONDAG)
        with self.assertRaises(ValueError):
            self._plaats(ZONDAG)
