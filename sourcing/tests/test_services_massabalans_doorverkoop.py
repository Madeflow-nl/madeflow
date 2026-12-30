"""Massabalans: verkochte grondstof zonder recept (zak meel) telt als uitgang van het ingrediënt."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine, OrderStatusLog
from production.models import StockProduction
from products.models import Product
from sourcing.services.massabalans import compute_massabalans, massabalans_doelen
from sourcing.services.massabalans_productie import vertrokken_grondstof
from sourcing.services.trace import _producten_met_ingredient
from sourcing.tests.test_services_massabalans import (
    IN_PERIODE,
    PERIODE_END,
    PERIODE_START,
    MassabalansTestMixin,
)

AMS = ZoneInfo("Europe/Amsterdam")


def _om(dag: date, uur: int = 12, minuut: int = 0) -> datetime:
    return datetime.combine(dag, time(uur, minuut), tzinfo=AMS)


class DoorverkoopMixin(MassabalansTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        self.zak = self._meel("Testmeel 20 kg", weight_grams=20000)

    def _meel(self, naam: str, **velden: Any) -> Product:
        basis: dict[str, Any] = {
            "tenant": self.tenant,
            "name": naam,
            "sku": f"SKU-{naam}",
            "vat_category": self.vat_laag,
            "biologisch": True,
            "is_active": True,
            "massabalans_ingredient": self.bio_ingredient,
        }
        basis.update(velden)
        return Product.objects.create(**basis)

    def _verkoop(
        self,
        product: Product,
        qty: int,
        *,
        status: str = "completed",
        afgerond: datetime | None = None,
        ingepakt: datetime | None = None,
        productie: date = IN_PERIODE,
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=_om(PERIODE_START, 8),
            total=Decimal("10.00"),
            status=status,
            production_date=productie,
            ingepakt_op=ingepakt,
            completed_at=(
                afgerond if afgerond is not None or status != "completed" else _om(IN_PERIODE)
            ),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )
        return order

    def _verbruikt(self) -> Decimal:
        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        return next(r.verbruikt_g for r in regels if r.ingredient_id == self.bio_ingredient.id)


class DoorverkoopTests(DoorverkoopMixin):
    def test_drie_zakken_van_20_kg_zijn_60_kg_uitgang(self) -> None:
        self._verkoop(self.zak, 3)

        self.assertEqual(self._verbruikt(), Decimal("60000"))

    def test_variant_telt_met_eigen_gewicht_via_koppeling_van_het_hoofdproduct(self) -> None:
        variant = self._meel(
            "Testmeel 5 kg", parent=self.zak, weight_grams=5000, massabalans_ingredient=None
        )
        self._verkoop(variant, 2)

        self.assertEqual(self._verbruikt(), Decimal("10000"))

    def test_variant_zonder_gewicht_telt_niet(self) -> None:
        variant = self._meel("Testmeel los", parent=self.zak, massabalans_ingredient=None)
        self._verkoop(variant, 4)

        self.assertEqual(self._verbruikt(), Decimal("0"))

    def test_winkelvoorraad_productie_van_een_zak_telt_niet(self) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=self.zak, production_date=IN_PERIODE, quantity=5
        )

        self.assertEqual(self._verbruikt(), Decimal("0"))

    def test_product_met_recept_telt_alleen_via_het_recept(self) -> None:
        Product.objects.filter(pk=self.product.pk).update(
            massabalans_ingredient=self.bio_ingredient
        )
        self._order(qty=2, status="completed", production_date=IN_PERIODE)

        self.assertEqual(self._verbruikt(), self._verwacht_verbruik_g(2))

    def test_geen_extra_queries_door_de_koppeling(self) -> None:
        self._verkoop(self.zak, 1)
        with CaptureQueriesContext(connection) as zonder_variant:
            compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        variant = self._meel(
            "Testmeel 1 kg", parent=self.zak, weight_grams=1000, massabalans_ingredient=None
        )
        self._verkoop(variant, 1)

        with CaptureQueriesContext(connection) as met_variant:
            compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        self.assertEqual(len(met_variant), len(zonder_variant))

    def test_vertrokken_grondstof_telt_geen_winkelvoorraad(self) -> None:
        self._verkoop(self.zak, 2)
        StockProduction.objects.create(
            tenant=self.tenant, product=self.zak, production_date=IN_PERIODE, quantity=7
        )

        self.assertEqual(
            vertrokken_grondstof(self.tenant, PERIODE_START, PERIODE_END), {self.zak.id: 2}
        )


class MeelBijVertrekTests(DoorverkoopMixin):
    """Een zak meel telt op de dag dat hij het huis uit gaat (besluit productowner 23 nov 2026)."""

    def _op(self, dag: date) -> dict[int, int]:
        return vertrokken_grondstof(self.tenant, dag, dag)

    def test_post_telt_op_de_dag_van_inpakken(self) -> None:
        dag = IN_PERIODE + timedelta(days=1)
        self._verkoop(self.zak, 1, ingepakt=_om(dag, 5, 39), afgerond=_om(dag + timedelta(days=1)))

        self.assertEqual(self._op(IN_PERIODE), {})
        self.assertEqual(self._op(dag), {self.zak.id: 1})

    def test_afhalen_telt_op_de_eerste_keer_klaar(self) -> None:
        order = self._verkoop(self.zak, 1, afgerond=_om(IN_PERIODE + timedelta(days=2), 17))
        for dag in (IN_PERIODE, IN_PERIODE + timedelta(days=1)):
            log = OrderStatusLog.objects.create(
                order=order, old_status="processing", new_status="ready_pickup"
            )
            OrderStatusLog.objects.filter(pk=log.pk).update(created_at=_om(dag, 7))

        self.assertEqual(self._op(IN_PERIODE), {self.zak.id: 1})
        self.assertEqual(self._op(IN_PERIODE + timedelta(days=1)), {})

    def test_zonder_klaar_telt_het_afronden(self) -> None:
        dag = IN_PERIODE + timedelta(days=3)
        self._verkoop(self.zak, 2, afgerond=_om(dag, 17, 25))

        self.assertEqual(self._op(dag), {self.zak.id: 2})

    def test_nog_in_behandeling_staat_nog_in_huis(self) -> None:
        self._verkoop(self.zak, 1, status="processing")

        self.assertEqual(vertrokken_grondstof(self.tenant, PERIODE_START, PERIODE_END), {})

    def test_geannuleerd_na_inpakken_telt_niet(self) -> None:
        self._verkoop(self.zak, 1, status="cancelled", ingepakt=_om(IN_PERIODE))

        self.assertEqual(vertrokken_grondstof(self.tenant, PERIODE_START, PERIODE_END), {})

    def test_moment_na_middernacht_telt_op_de_nederlandse_dag(self) -> None:
        # 23:30 UTC op de 6e is 01:30 in Amsterdam op de 7e (zomertijd).
        utc = datetime.combine(IN_PERIODE, time(23, 30), tzinfo=ZoneInfo("UTC"))
        self._verkoop(self.zak, 1, afgerond=utc)

        self.assertEqual(self._op(IN_PERIODE), {})
        self.assertEqual(self._op(IN_PERIODE + timedelta(days=1)), {self.zak.id: 1})

    def test_productiedatum_buiten_de_periode_vertrek_erbinnen_telt(self) -> None:
        self._verkoop(
            self.zak, 1, productie=PERIODE_START - timedelta(days=2), afgerond=_om(PERIODE_START)
        )

        self.assertEqual(self._verbruikt(), Decimal("20000"))

    def test_andere_bakkerij_telt_niet(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-meel")
        vreemd = Product.objects.create(tenant=ander, name="Vreemd meel", sku="VM1")
        order = Order.objects.create(
            tenant=ander,
            customer=self.customer,
            order_date=_om(PERIODE_START, 8),
            total=Decimal("5.00"),
            status="completed",
            production_date=IN_PERIODE,
            completed_at=_om(IN_PERIODE),
        )
        OrderLine.objects.create(
            order=order, product=vreemd, quantity=3, unit_price=1, total_price=3
        )

        self.assertEqual(vertrokken_grondstof(self.tenant, PERIODE_START, PERIODE_END), {})

    def test_trace_telt_de_zak_op_de_vertrekdag(self) -> None:
        dag = IN_PERIODE + timedelta(days=1)
        self._verkoop(self.zak, 1, productie=IN_PERIODE, ingepakt=_om(dag))

        refs = _producten_met_ingredient(
            self.tenant, self.bio_ingredient.id, dag, dag, massabalans_doelen(self.tenant)
        )

        self.assertEqual([(r.product_id, r.aantal) for r in refs], [(self.zak.id, 1)])
