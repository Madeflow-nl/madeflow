"""Tests voor het capacity-breakdown endpoint (CapacityBreakdownSerializer).

Dekt de response-shape voor de limieten-modal (CapacityLayerSerializer,
CapacityBreakdownQuerySerializer): happy path, datumvalidatie, tenant-isolatie,
rol-eisen en variant-naar-root-resolutie. Vaste datums, geen live klok.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from api.serializers.product_capacity import CapacityBreakdownSerializer
from api.serializers.product_mgmt import PoolBakSerializer, PoolDetailSerializer
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import (
    DailyCapacityOverride,
    DoughPool,
    DoughPoolMember,
    DoughPoolOverride,
    Product,
)
from products.services.capacity_breakdown import CapacityBreakdown, CapacityLayerInfo
from products.services.dough_breakdown import PoolBakDetail, PoolDetail

DAY = date(2026, 4, 15)  # woensdag; week = ma 2026-04-13 .. zo 2026-04-19
WEEK_MON = date(2026, 4, 13)


def _breakdown_url(pk: int, query: str = f"?date={DAY.isoformat()}") -> str:
    return f"/api/products/manage/{pk}/capacity-breakdown/{query}"


class _BreakdownTestMixin:
    """Order-helper + laag-lookup voor breakdown-endpoint-tests."""

    def _make_order_with_line(
        self, tenant: Any, customer: Any, product: Product, quantity: int, pickup_date: date
    ) -> Order:
        order = Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_date=pickup_date,
            status="processing",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00") * quantity,
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.09") * quantity,
        )
        return order

    def _layer(self, data: dict[str, Any], kind: str) -> dict[str, Any]:
        return next(layer for layer in data["layers"] if layer["kind"] == kind)


class CapacityBreakdownEndpointTests(_BreakdownTestMixin, MadeFlowTestCase):
    """GET /api/products/manage/<pk>/capacity-breakdown/?date=YYYY-MM-DD."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)  # owner >= baker

    def test_happy_path_rozijnenbrood(self) -> None:
        """Dag-instelling 15 bij weekplan 11: de override bindt, effective 11.

        De weektelling laat de override-dag weg (4 van de 7 stonden op woensdag).
        """
        product = Product.objects.create(
            name="Rozijnenbrood", tenant=self.tenant, weekly_capacity=11
        )
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=15, tenant=self.tenant
        )
        self._make_order_with_line(self.tenant, self.customer, product, 4, DAY)
        self._make_order_with_line(self.tenant, self.customer, product, 3, WEEK_MON)

        resp = self.api.get(_breakdown_url(product.pk))

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["effective_available"], 11)
        day_fixed = self._layer(data, "day_fixed")
        self.assertIsNone(day_fixed["capacity"])
        self.assertFalse(day_fixed["binding"])
        day_override = self._layer(data, "day_override")
        self.assertEqual(day_override["capacity"], 15)
        self.assertEqual(day_override["ordered"], 4)
        self.assertEqual(day_override["available"], 11)
        self.assertTrue(day_override["binding"])
        week = self._layer(data, "week")
        self.assertEqual(week["capacity"], 11)
        self.assertEqual(week["ordered"], 3)
        self.assertEqual(week["available"], 8)
        self.assertFalse(week["binding"])
        self.assertEqual(week["window_start"], "2026-04-13")
        self.assertEqual(week["window_end"], "2026-04-19")

    def test_missing_date_returns_400(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        resp = self.api.get(_breakdown_url(product.pk, query=""))
        self.assertEqual(resp.status_code, 400)

    def test_invalid_date_returns_400(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        resp = self.api.get(_breakdown_url(product.pk, query="?date=geen-datum"))
        self.assertEqual(resp.status_code, 400)

    def test_variant_id_resolves_to_root_breakdown(self) -> None:
        """Een variant-id geeft de lagen van zijn capacity_root terug."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=10)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        self._make_order_with_line(self.tenant, self.customer, variant, 4, DAY)

        resp = self.api.get(_breakdown_url(variant.pk))

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        day_fixed = self._layer(data, "day_fixed")
        self.assertEqual(day_fixed["capacity"], 10)
        self.assertEqual(day_fixed["ordered"], 4)
        self.assertEqual(data["effective_available"], 6)
        # root_id wijst naar de parent zodat de modal daar bewerkt, niet op de variant
        self.assertEqual(data["root_id"], parent.pk)

    def test_anonymous_is_rejected(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        resp = APIClient().get(_breakdown_url(product.pk))
        self.assertIn(resp.status_code, [401, 403])

    def test_role_below_baker_returns_403(self) -> None:
        """Kassa-rol (onder baker) mag de breakdown niet lezen."""
        cashier = User.objects.create_user(username="kassa", password="testpass123")
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        api = APIClient()
        api.force_authenticate(user=cashier)
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        resp = api.get(_breakdown_url(product.pk))
        self.assertEqual(resp.status_code, 403)


class CapacityBreakdownTenantIsolationTests(_BreakdownTestMixin, TwoTenantTestCase):
    """Cross-tenant product-id lekt geen data (404 via for_tenant-scoping)."""

    def test_other_tenant_product_returns_404(self) -> None:
        other_product = Product.objects.create(
            name="Brood", tenant=self.other_tenant, daily_capacity=10
        )
        api = APIClient()
        api.force_authenticate(user=self.user)
        resp = api.get(_breakdown_url(other_product.pk))
        self.assertEqual(resp.status_code, 404)


class CapacityBreakdownTweeGetallenTests(_BreakdownTestMixin, MadeFlowTestCase):
    """De response draagt naast de begrenzende telling ook het werkelijke totaal.

    Zonder die twee getallen kan de modal niet melden "hiermee kom je deze week
    op 37 terwijl je weekplan 11 is" zonder zelf te tellen.
    """

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def test_week_layer_exposes_both_counts_and_the_overshoot(self) -> None:
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        self._make_order_with_line(self.tenant, self.customer, product, 30, thursday)
        self._make_order_with_line(self.tenant, self.customer, product, 7, WEEK_MON)

        resp = self.api.get(_breakdown_url(product.pk, query=f"?date={friday.isoformat()}"))

        self.assertEqual(resp.status_code, 200)
        week = self._layer(resp.json(), "week")
        self.assertEqual(week["ordered"], 7)
        self.assertEqual(week["ordered_total"], 37)
        self.assertEqual(week["exceeds_by"], 26)
        self.assertEqual(week["available"], 4)

    def test_fields_are_null_on_day_rows(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)

        data = self.api.get(_breakdown_url(product.pk)).json()

        for kind in ("day_fixed", "day_override"):
            layer = self._layer(data, kind)
            self.assertIsNone(layer["ordered_total"], kind)
            self.assertIsNone(layer["exceeds_by"], kind)

    def test_exceeds_by_is_zero_when_within_plan(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=20)
        self._make_order_with_line(self.tenant, self.customer, product, 8, WEEK_MON)

        week = self._layer(self.api.get(_breakdown_url(product.pk)).json(), "week")

        self.assertEqual(week["ordered_total"], 8)
        self.assertEqual(week["exceeds_by"], 0)


class PoolDetailInDeResponseTests(_BreakdownTestMixin, MadeFlowTestCase):
    """De pot-rij draagt het detail dat de modal bewerkbaar maakt."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3]}
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=schema
        )
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=self.brood,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )

    def test_pot_rij_draagt_bakken_en_verbruik_in_kilos(self) -> None:
        self._make_order_with_line(self.tenant, self.customer, self.brood, 3, DAY)
        StockProduction.objects.create(
            tenant=self.tenant, product=self.brood, production_date=DAY, quantity=2
        )

        pool = self._layer(self.api.get(_breakdown_url(self.brood.pk)).json(), "pool")["pool"]

        self.assertEqual(pool["pool_id"], self.pool.pk)
        self.assertEqual(pool["pool_name"], "Wit basisdeeg")
        self.assertEqual(pool["ordered_kilos"], "3.000")
        self.assertEqual(pool["extra_kilos"], "2.000")
        self.assertEqual(pool["free_kilos"], "5.000")
        self.assertEqual(pool["kilos_per_piece"], "1.000")
        self.assertEqual(len(pool["bakken"]), 1)
        self.assertEqual(pool["bakken"][0]["date"], DAY.isoformat())
        self.assertEqual(pool["bakken"][0]["kilos"], "10.000")
        self.assertFalse(pool["bakken"][0]["is_override"])
        self.assertIsNone(pool["bakken"][0]["schedule_kilos"])

    def test_uitzondering_komt_als_bron_mee(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.pool, tenant=self.tenant, date=DAY, kilos=Decimal("4.000")
        )

        bak = self._layer(self.api.get(_breakdown_url(self.brood.pk)).json(), "pool")["pool"][
            "bakken"
        ][0]

        self.assertTrue(bak["is_override"])
        self.assertEqual(bak["kilos"], "4.000")
        self.assertEqual(bak["schedule_kilos"], "10.000")

    def test_andere_lagen_dragen_geen_pot_detail(self) -> None:
        product = Product.objects.create(name="Taart", tenant=self.tenant, daily_capacity=10)

        data = self.api.get(_breakdown_url(product.pk)).json()

        self.assertTrue(all(layer["pool"] is None for layer in data["layers"]))


class PoolDetailSerializerVormTests(MadeFlowTestCase):
    """PoolDetailSerializer en PoolBakSerializer geven de NamedTuples ongewijzigd door."""

    def test_de_serializer_geeft_kilos_met_drie_decimalen(self) -> None:
        detail = PoolDetail(
            pool_id=7,
            pool_name="Wit basisdeeg",
            bakken=(
                PoolBakDetail(
                    date=DAY,
                    kilos=Decimal("4.000"),
                    is_override=True,
                    schedule_kilos=Decimal("10.000"),
                ),
            ),
            ordered_kilos=Decimal("3.000"),
            extra_kilos=Decimal("0.500"),
            free_kilos=Decimal("0.500"),
            kilos_per_piece=Decimal("0.875"),
        )

        data = PoolDetailSerializer(detail).data

        self.assertEqual(data["pool_id"], 7)
        self.assertEqual(data["pool_name"], "Wit basisdeeg")
        self.assertEqual(data["ordered_kilos"], "3.000")
        self.assertEqual(data["extra_kilos"], "0.500")
        self.assertEqual(data["free_kilos"], "0.500")
        self.assertEqual(data["kilos_per_piece"], "0.875")
        self.assertEqual(
            PoolBakSerializer(detail.bakken[0]).data["schedule_kilos"],
            "10.000",
        )


class BreakdownExtraVeldTests(_BreakdownTestMixin, MadeFlowTestCase):
    """``extra`` zegt welk deel van ``ordered`` uit de productiematrix komt."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def test_extra_staat_apart_op_de_planningslagen(self) -> None:
        product = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=40)
        self._make_order_with_line(self.tenant, self.customer, product, 32, DAY)
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=DAY, quantity=10
        )

        data = self.api.get(_breakdown_url(product.pk)).json()

        dag = self._layer(data, "day_fixed")
        self.assertEqual((dag["ordered"], dag["extra"], dag["available"]), (42, 10, 0))
        self.assertEqual(self._layer(data, "week")["extra"], 10)
        self.assertEqual(data["effective_available"], 0)


class PreparedLaagSerializerTests(SimpleTestCase):
    """De response-shape kent kind ``prepared`` (deeg ligt vast).

    Een directe serializer-test: geen klok, geen database. Hij bewijst dat een
    bereide-stand-laag ongeschonden door de response komt (kind, stand, vrij,
    binding), zodat de modal erop kan reageren.
    """

    def test_prepared_laag_komt_ongeschonden_door(self) -> None:
        breakdown = CapacityBreakdown(
            layers=[
                CapacityLayerInfo(
                    kind="prepared",
                    window_start=DAY,
                    window_end=DAY,
                    capacity=11,
                    ordered=9,
                    available=2,
                    binding=True,
                ),
                CapacityLayerInfo(
                    kind="day_fixed",
                    window_start=DAY,
                    window_end=DAY,
                    capacity=1,
                    ordered=9,
                    available=0,
                    binding=False,
                ),
            ],
            effective_available=2,
            root_id=7,
            prepared_since=datetime(2026, 5, 6, 6, 0, tzinfo=UTC),
        )

        data = CapacityBreakdownSerializer(breakdown).data

        self.assertEqual(data["effective_available"], 2)
        self.assertEqual(data["root_id"], 7)
        self.assertIsNotNone(data["prepared_since"])
        prepared = next(laag for laag in data["layers"] if laag["kind"] == "prepared")
        self.assertEqual(prepared["capacity"], 11)
        self.assertEqual(prepared["ordered"], 9)
        self.assertEqual(prepared["available"], 2)
        self.assertTrue(prepared["binding"])
        self.assertIsNone(prepared["pool"])
