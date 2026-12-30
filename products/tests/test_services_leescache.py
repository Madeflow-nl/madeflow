"""De leescache van de voorspelling: zelfde uitkomst als de muur, uit minder vragen.

``products/services/leescache.py`` verandert geen rekenregel; hij levert de
gegevens. Deze tests bewijzen dat: per dag rekent dezelfde toets een keer zonder
cache (zoals het plaatsen) en een keer met de cache van een hele voorspelling,
over alle soorten limieten tegelijk. Niet mergen als de gelijkheid rood is: dan
zegt de kalender "vol" terwijl bestellen lukt, of andersom.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.services.order_create import OrderLineInput, _validate_capacity
from orders.services.passende_dag import volle_dagen_voor_mandje
from production.models import StockProduction
from products.models import (
    DailyCapacityOverride,
    DoughPool,
    DoughPoolMember,
    DoughPoolOverride,
    PeriodCapacityLimit,
    Product,
)
from products.services import leescache

VRIJDAG = datetime.date(2026, 5, 8)  # FrozenTimeMixin.FIXED_NOW is woensdag 6 mei
DAGEN = [VRIJDAG + datetime.timedelta(days=i) for i in range(14)]


def _bakschema() -> dict[str, object]:
    """Vrijdag bakt voor vrijdag en zaterdag, dinsdag alleen voor dinsdag."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["5"] = {"bakes": True, "kilos": "12.000", "serves": [5, 6]}
    schema["2"] = {"bakes": True, "kilos": "6.000", "serves": [2]}
    return schema


class _Opzet(FrozenTimeMixin, MadeFlowTestCase):
    """Alle soorten limieten in een bakkerij, met verkoop die sommige dagen vol maakt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.extra_telt_in_limiet = True
        self.tenant.voorraad_actief = True
        self.tenant.production_lead_days = 1
        self.tenant.save()
        self.pool = DoughPool.objects.create(
            name="Desem", tenant=self.tenant, bake_schedule=_bakschema()
        )
        self.pain = self._lid("Pain", 1000)
        self.zondag = self._lid("Zondag", 800)
        self.dag = self._product("Dag", daily_capacity=6)
        self.week = self._product("Week", weekly_capacity=15)
        self.periode = self._product("Periode")
        self.variant = self._product("Week klein", parent=self.week)
        self.mes = self._product("Mes", houd_voorraad=True)
        PeriodCapacityLimit.objects.create(
            product=self.periode,
            tenant=self.tenant,
            start_date=VRIJDAG - datetime.timedelta(days=20),
            end_date=VRIJDAG + datetime.timedelta(days=40),
            capacity=12,
        )
        DailyCapacityOverride.objects.create(
            product=self.dag, tenant=self.tenant, date=DAGEN[3], capacity=1
        )
        DoughPoolOverride.objects.create(
            pool=self.pool, tenant=self.tenant, date=DAGEN[7], kilos=Decimal("3.000")
        )
        StockProduction.objects.create(
            tenant=self.tenant, product=self.mes, production_date=VRIJDAG, quantity=3
        )
        StockProduction.objects.create(
            tenant=self.tenant, product=self.dag, production_date=DAGEN[0], quantity=2
        )
        self._verkoop()

    def _product(self, naam: str, **extra: Any) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"SKU-{naam}",
            is_active=True,
            vat_category=self.vat_laag,
            **extra,
        )

    def _lid(self, naam: str, gram: int) -> Product:
        product = self._product(naam)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal(gram),
        )
        return product

    def _besteld(
        self,
        product: Product,
        aantal: int,
        dag: datetime.date,
        *,
        bezorgen: bool = False,
        status: str = "processing",
        split_parent: bool = False,
    ) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=None if bezorgen else dag,
            delivery_date=dag if bezorgen else None,
            status=status,
            is_split_parent=split_parent,
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal("0.00"),
        )

    def _verkoop(self) -> None:
        for i, dag in enumerate(DAGEN):
            self._besteld(self.pain, 4 + i % 3, dag)
            self._besteld(self.zondag, 2, dag, bezorgen=True)
            self._besteld(self.dag, 3 + i % 2, dag)
            self._besteld(self.variant, 2, dag)
            self._besteld(self.periode, 1, dag)
            if i % 3 == 0:
                self._besteld(self.dag, 2, dag, bezorgen=True)
                self._besteld(self.week, 2, dag, bezorgen=True)
        self._besteld(self.dag, 50, DAGEN[1], status="cancelled")
        self._besteld(self.dag, 50, DAGEN[2], split_parent=True)
        self._besteld(self.mes, 1, VRIJDAG)

    def _toets(
        self, regels: list[tuple[Product, int]], dag: datetime.date, plafond: bool
    ) -> list[CapacityProblem]:
        lines = [OrderLineInput(product_id=p.pk, quantity=n) for p, n in regels]
        producten = {p.pk: p for p, _n in regels}
        try:
            _validate_capacity(
                lines, producten, dag, self.tenant, vak_als_plafond=plafond, vergrendel=False
            )
        except CapacityError as exc:
            return list(exc.problems)
        return []


MANDJES: list[list[tuple[str, int]]] = [
    [("pain", 3), ("zondag", 3)],
    [("pain", 8)],
    [("dag", 2), ("week", 2), ("variant", 1), ("periode", 1)],
    [("mes", 2), ("dag", 1)],
    [("pain", 2), ("zondag", 2), ("dag", 3), ("week", 4), ("periode", 2), ("mes", 3)],
]


class LeescacheGelijkAanMuurTests(_Opzet):
    def _mandje(self, namen: list[tuple[str, int]]) -> list[tuple[Product, int]]:
        return [(getattr(self, naam), aantal) for naam, aantal in namen]

    def test_elke_dag_elk_mandje_zelfde_problemen_met_en_zonder_cache(self) -> None:
        """De kern: elk soort limiet, elke dag, beide plafonds."""
        problemen_gezien = 0
        for namen in MANDJES:
            regels = self._mandje(namen)
            for plafond in (True, False):
                zonder = {dag: self._toets(regels, dag, plafond) for dag in DAGEN}
                with leescache.leescache(self.tenant, DAGEN):
                    met = {dag: self._toets(regels, dag, plafond) for dag in DAGEN}
                for dag in DAGEN:
                    with self.subTest(mandje=namen, plafond=plafond, dag=dag):
                        self.assertEqual(met[dag], zonder[dag])
                problemen_gezien += sum(1 for p in zonder.values() if p)
        # Een gelijkheid tussen twee lege lijsten bewijst niets: er moet iets vol zijn.
        self.assertGreater(problemen_gezien, 10)

    def test_volle_dagen_gelijk_aan_toets_per_dag(self) -> None:
        regels = self._mandje(MANDJES[-1])
        verwacht = {dag for dag in DAGEN if self._toets(regels, dag, True)}
        self.assertTrue(verwacht)
        uitkomst = volle_dagen_voor_mandje(self.tenant, [(p.pk, n) for p, n in regels], DAGEN, None)
        self.assertEqual(uitkomst, verwacht)

    def test_cache_staat_daarna_weer_uit(self) -> None:
        with leescache.leescache(self.tenant, DAGEN):
            self.assertIsNotNone(leescache.actief())
        self.assertIsNone(leescache.actief())

    def test_andere_tenant_leest_zelf(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-leescache")
        with leescache.leescache(self.tenant, DAGEN):
            cache = leescache.actief()
            assert cache is not None
            self.assertFalse(cache.dekt(ander, DAGEN))
            self.assertFalse(cache.dekt(self.tenant, [DAGEN[0] - datetime.timedelta(days=30)]))
            self.assertTrue(cache.dekt(self.tenant, DAGEN))


class LeescacheVragenTests(_Opzet):
    def test_veertien_dagen_kosten_geen_vragen_per_product_per_dag(self) -> None:
        """Vangrail: zonder cache waren dit er ruim 600 voor dit mandje."""
        regels = [(p.pk, 1) for p in (self.pain, self.zondag, self.dag, self.week, self.periode)]
        with CaptureQueriesContext(connection) as vragen:
            volle_dagen_voor_mandje(self.tenant, regels, DAGEN, None)
        self.assertLess(len(vragen), 120)
