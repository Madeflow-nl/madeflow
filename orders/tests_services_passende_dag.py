"""``eerste_passende_dag`` en ``volle_dagen_voor_mandje``: de voorspelling naast de muur.

De vergelijking met ``_validate_capacity`` op dezelfde data bewijst dat ze niet
uit elkaar lopen; de spion op ``select_for_update`` dat de voorspelling niets
grendelt (sqlite laat ``FOR UPDATE`` uit de SQL weg, dus de SQL zelf bewijst dat
lokaal niet).
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.db import connection
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.capacity_error import CapacityError
from orders.services.order_create import OrderLineInput, _validate_capacity
from orders.services.passende_dag import (
    MAX_DAGEN,
    cap_problemen_op_dag,
    eerste_passende_dag,
    volle_dagen_voor_mandje,
)
from products.models import DoughPool, DoughPoolMember, Product, VatCategory

VRIJDAG = datetime.date(2026, 5, 8)  # FrozenTimeMixin.FIXED_NOW is woensdag 6 mei
ZATERDAG = datetime.date(2026, 5, 9)


def _bakschema() -> dict[str, object]:
    """Vrijdag en zaterdag elk een eigen bak van 10 kg."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["5"] = {"bakes": True, "kilos": "10.000", "serves": [5]}
    schema["6"] = {"bakes": True, "kilos": "10.000", "serves": [6]}
    return schema


class _Basis(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = self._product("Brood")

    def _product(self, naam: str, **extra: Any) -> Product:
        return Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag, **extra
        )

    def _al_besteld(self, product: Product, aantal: int, dag: datetime.date) -> None:
        eerder = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=dag,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=eerder,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal("0.00"),
        )


class EerstePassendeDagTests(_Basis):
    def test_mandje_past_op_de_eerste_kandidaat(self) -> None:
        self.brood.daily_capacity = 10
        self.brood.save(update_fields=["daily_capacity"])
        dag = eerste_passende_dag(
            self.tenant, [(self.brood.pk, 2)], [VRIJDAG, ZATERDAG], self.customer
        )
        self.assertEqual(dag, VRIJDAG)

    def test_deels_vrijdag_kan_er_een_zaterdag_twee(self) -> None:
        self.brood.daily_capacity = 2
        self.brood.save(update_fields=["daily_capacity"])
        self._al_besteld(self.brood, 1, VRIJDAG)
        regels = [(self.brood.pk, 2)]
        self.assertEqual(
            eerste_passende_dag(self.tenant, regels, [VRIJDAG, ZATERDAG], self.customer),
            ZATERDAG,
        )
        self.assertEqual(
            volle_dagen_voor_mandje(self.tenant, regels, [VRIJDAG, ZATERDAG], self.customer),
            {VRIJDAG},
        )

    def test_niets_past_binnen_het_venster(self) -> None:
        self.brood.daily_capacity = 1
        self.brood.save(update_fields=["daily_capacity"])
        dagen = [VRIJDAG + datetime.timedelta(days=i) for i in range(MAX_DAGEN + 3)]
        regels = [(self.brood.pk, 2)]
        self.assertIsNone(eerste_passende_dag(self.tenant, regels, dagen, self.customer))
        self.assertEqual(
            volle_dagen_voor_mandje(self.tenant, regels, dagen, self.customer),
            set(dagen[:MAX_DAGEN]),
        )

    def test_product_niet_op_deze_weekdag_telt_als_past_niet(self) -> None:
        self.brood.available_days = [6]
        self.brood.save(update_fields=["available_days"])
        regels = [(self.brood.pk, 1)]
        self.assertEqual(
            eerste_passende_dag(self.tenant, regels, [VRIJDAG, ZATERDAG], self.customer),
            ZATERDAG,
        )

    def test_leeg_mandje_geen_dag_geen_crash(self) -> None:
        self.assertIsNone(eerste_passende_dag(self.tenant, [], [VRIJDAG], self.customer))
        self.assertEqual(volle_dagen_voor_mandje(self.tenant, [], [VRIJDAG], None), set())
        self.assertIsNone(
            eerste_passende_dag(self.tenant, [(self.brood.pk, 0)], [VRIJDAG], self.customer)
        )

    def test_inactief_product_maakt_geen_dag_vol(self) -> None:
        """Het plaatsen weigert een inactief product apart; hier telt het niet mee."""
        weg = self._product("Uit het assortiment", daily_capacity=0)
        weg.is_active = False
        weg.save(update_fields=["is_active"])
        regels = [(self.brood.pk, 1), (weg.pk, 1)]
        self.assertEqual(
            eerste_passende_dag(self.tenant, regels, [VRIJDAG, ZATERDAG], self.customer),
            VRIJDAG,
        )
        self.assertEqual(
            volle_dagen_voor_mandje(self.tenant, regels, [VRIJDAG], self.customer), set()
        )

    def test_product_van_andere_tenant_telt_nooit_mee(self) -> None:
        ander = Tenant.objects.create(name="Andere bakker", slug="andere-passende-dag")
        vreemd = Product.objects.create(
            tenant=ander,
            name="Vreemd",
            is_active=True,
            daily_capacity=0,
            vat_category=VatCategory.objects.create(
                tenant=ander, name="Laag", slug="laag-pd", rate=Decimal("9")
            ),
        )
        self.assertIsNone(
            eerste_passende_dag(self.tenant, [(vreemd.pk, 5)], [VRIJDAG], self.customer)
        )
        self.assertEqual(
            volle_dagen_voor_mandje(self.tenant, [(vreemd.pk, 5)], [VRIJDAG], self.customer),
            set(),
        )


class PotVrijdagVolTests(_Basis):
    """De Alex-casus: vrijdag zit de bak bijna vol, zaterdag is hij leeg."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Zondagsbrood", tenant=self.tenant, bake_schedule=_bakschema()
        )
        self.pain = self._lid("Pain aux Ceréalés")
        self.zondag = self._lid("Zondagsbrood")
        self._al_besteld(self.pain, 9, VRIJDAG)
        self.regels = [(self.pain.pk, 1), (self.zondag.pk, 1)]

    def _lid(self, naam: str) -> Product:
        product = self._product(naam)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def test_vrijdag_pot_vol_zaterdag_vrij(self) -> None:
        dagen = [VRIJDAG, ZATERDAG]
        self.assertEqual(
            eerste_passende_dag(self.tenant, self.regels, dagen, self.customer), ZATERDAG
        )
        self.assertEqual(
            volle_dagen_voor_mandje(self.tenant, self.regels, dagen, self.customer), {VRIJDAG}
        )

    def test_voorspelling_en_muur_zeggen_hetzelfde(self) -> None:
        """Niet mergen als dit rood is: dan lopen voorspelling en muur uiteen."""
        self._al_besteld(self.zondag, 8, ZATERDAG)
        dagen = [VRIJDAG + datetime.timedelta(days=i) for i in range(MAX_DAGEN)]
        producten = {p.pk: p for p in (self.pain, self.zondag)}
        for regels in (self.regels, [(self.pain.pk, 1)], [(self.zondag.pk, 3)]):
            lines = [OrderLineInput(product_id=pid, quantity=n) for pid, n in regels]
            vol = volle_dagen_voor_mandje(self.tenant, regels, dagen, self.customer)
            for dag in dagen:
                try:
                    _validate_capacity(lines, producten, dag, self.tenant)
                    muur_laat_door = True
                except CapacityError:
                    muur_laat_door = False
                with self.subTest(regels=regels, dag=dag):
                    self.assertEqual(dag not in vol, muur_laat_door)

    def test_problemen_op_dag_zijn_die_van_de_muur(self) -> None:
        [probleem] = cap_problemen_op_dag(self.tenant, self.regels, VRIJDAG, self.customer)
        self.assertEqual(probleem.pool_id, self.pool.pk)
        self.assertEqual(cap_problemen_op_dag(self.tenant, self.regels, ZATERDAG, None), [])
        self.assertEqual(cap_problemen_op_dag(self.tenant, [], VRIJDAG, None), [])

    def test_voorspelling_grendelt_niets(self) -> None:
        echt = QuerySet.select_for_update
        with patch.object(QuerySet, "select_for_update", autospec=True, side_effect=echt) as spion:
            volle_dagen_voor_mandje(self.tenant, self.regels, [VRIJDAG, ZATERDAG], None)
        self.assertEqual(spion.call_count, 0)

    def test_muur_grendelt_wel(self) -> None:
        """Tegenproef: zonder deze zou de spion hierboven niets bewijzen."""
        echt = QuerySet.select_for_update
        lines = [OrderLineInput(product_id=pid, quantity=n) for pid, n in self.regels]
        producten = {p.pk: p for p in (self.pain, self.zondag)}
        with patch.object(QuerySet, "select_for_update", autospec=True, side_effect=echt) as spion:
            _validate_capacity(lines, producten, ZATERDAG, self.tenant)
        self.assertGreater(spion.call_count, 0)

    def test_query_budget_per_dag(self) -> None:
        """Gemeten (10 okt 2026): 1 productquery plus 32 per dag, twee potleden."""
        with CaptureQueriesContext(connection) as queries:
            volle_dagen_voor_mandje(self.tenant, self.regels, [VRIJDAG, ZATERDAG], self.customer)
        self.assertLessEqual(len(queries), 1 + 2 * PER_DAG_MET_POT)


PER_DAG_MET_POT = 32
