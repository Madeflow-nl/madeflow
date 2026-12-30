"""Tests voor de pakbon-batchservice: contexten bouwen en orders van een dag selecteren."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from branding.services_packbon import get_packbon_sort_settings
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.pakbon_batch import (
    apply_sort_settings,
    pakbon_orders_voor_dag,
    verzamel_pakbonnen,
)
from products.models import Product

# Querybudget voor verzamel_pakbonnen op pakbon_orders_voor_dag, gemeten met een
# bestaande (gecachete) BrandKit: een vast deel (orders, regels en producten via
# de prefetch) en een deel per order dat in build_packing_slip_context zit
# (verzendadres en twee keer BakerySettings; buiten scope van pakbon-autoprint).
# Orderregels kosten geen query per order meer.
VASTE_QUERIES = 3
QUERIES_PER_ORDER = 3


class PakbonBatchServiceBase(FrozenTimeMixin, TwoTenantTestCase):
    """Gedeelde opzet: bevroren tijd, een locatie en een product per tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.vandaag = timezone.localdate()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )

    def _order(self, **overrides: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "fulfilment_type": "pickup",
            "pickup_date": self.vandaag,
            "pickup_location": self.location,
            "total": Decimal("10.00"),
        }
        velden.update(overrides)
        order = Order.objects.create(**velden)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        return order


class VerzamelPakbonnenTests(PakbonBatchServiceBase):
    def test_drie_geldige_orders_geven_drie_contexten_met_de_pakbon_sleutels(self) -> None:
        orders = [self._order() for _ in range(3)]

        packing_slips, skipped = verzamel_pakbonnen(
            self.tenant, pakbon_orders_voor_dag(self.tenant, self.vandaag)
        )

        self.assertEqual(skipped, [])
        self.assertEqual([slip["order"].pk for slip in packing_slips], [o.pk for o in orders])
        for slip in packing_slips:
            for sleutel in ("order", "order_lines", "pakbon_number", "pickup_date", "notes"):
                self.assertIn(sleutel, slip)
            self.assertEqual(slip["total_quantity"], 2)
            self.assertEqual(slip["pickup_date"], self.vandaag)
            self.assertIn("sort_label", slip)

    def test_overslaan_redenen_hebben_dezelfde_tekst_als_de_view(self) -> None:
        zonder_datum = self._order(pickup_date=None)
        split_parent = self._order(is_split_parent=True)
        orders = Order.objects.for_tenant(self.tenant).prefetch_related("lines__product")

        packing_slips, skipped = verzamel_pakbonnen(self.tenant, orders.order_by("id"))

        self.assertEqual(packing_slips, [])
        self.assertEqual(
            skipped,
            [
                f"Order #{zonder_datum.order_number} (missing date)",
                f"Order #{split_parent.order_number} (split parent, use child orders)",
            ],
        )

    def test_querybudget_ligt_vast_en_orderregels_kosten_geen_query_per_order(self) -> None:
        get_packbon_sort_settings(self.tenant)  # BrandKit aanmaken en cachen, zoals in productie
        for aantal in (1, 5):
            with self.subTest(aantal=aantal):
                Order.objects.for_tenant(self.tenant).delete()
                for _ in range(aantal):
                    self._order()

                with self.assertNumQueries(VASTE_QUERIES + QUERIES_PER_ORDER * aantal):
                    packing_slips, _ = verzamel_pakbonnen(
                        self.tenant, pakbon_orders_voor_dag(self.tenant, self.vandaag)
                    )

                self.assertEqual(len(packing_slips), aantal)

    def test_apply_sort_settings_valt_terug_op_sku_bij_corrupte_instelling(self) -> None:
        order = self._order()
        lines = list(order.lines.select_related("product"))

        sorted_lines, label = apply_sort_settings(
            lines, {"strategy": "bogus", "direction": "asc", "show_sort_info": True}
        )

        self.assertEqual([line.pk for line in sorted_lines], [line.pk for line in lines])
        self.assertTrue(label)


class PakbonOrdersVoorDagTests(PakbonBatchServiceBase):
    def _ids(self, datum: date | None = None) -> list[int]:
        return list(
            pakbon_orders_voor_dag(self.tenant, datum or self.vandaag).values_list("id", flat=True)
        )

    def test_afhaal_en_bezorgorder_op_de_dag_tellen_mee(self) -> None:
        afhaal = self._order()
        bezorg = self._order(
            fulfilment_type="delivery", pickup_date=None, delivery_date=self.vandaag
        )

        self.assertEqual(sorted(self._ids()), sorted([afhaal.pk, bezorg.pk]))

    def test_andere_dag_onbetaald_geannuleerd_toonbank_en_split_parent_vallen_af(self) -> None:
        gisteren = self.vandaag - timedelta(days=1)
        self._order(pickup_date=gisteren)
        self._order(fulfilment_type="delivery", pickup_date=None, delivery_date=gisteren)
        for status in ("pending", "cancelled", "refunded", "failed"):
            self._order(status=status)
        self._order(fulfilment_type="counter", pickup_date=None)
        self._order(fulfilment_type="counter")
        self._order(is_split_parent=True)
        geldige = [self._order(status=s) for s in ("processing", "ready_pickup", "completed")]

        self.assertEqual(self._ids(), [o.pk for o in geldige])

    def test_order_van_andere_tenant_valt_af(self) -> None:
        eigen = self._order()
        self._order(
            tenant=self.other_tenant,
            customer=self.other_customer,
            pickup_location=PickupLocation.objects.create(name="Ander", tenant=self.other_tenant),
        )

        self.assertEqual(self._ids(), [eigen.pk])

    def test_volgorde_is_klantnaam_dan_id(self) -> None:
        self.customer.name = "Zwart"
        self.customer.save(update_fields=["name"])
        klant_a = type(self.customer).objects.create(
            tenant=self.tenant, name="Aalbers", price_category=self.price_category
        )
        laatste_z = self._order()
        eerste_a = self._order(customer=klant_a)
        tweede_a = self._order(customer=klant_a)

        self.assertEqual(self._ids(), [eerste_a.pk, tweede_a.pk, laatste_z.pk])

    def test_tenant_none_geeft_lege_queryset_zonder_query(self) -> None:
        self._order()

        with self.assertNumQueries(0):
            self.assertEqual(list(pakbon_orders_voor_dag(None, self.vandaag)), [])
