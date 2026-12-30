"""De winkel-extra aanpassen op een dag waarvan het deeg vastligt."""

from __future__ import annotations

from datetime import date

from django.db import transaction

from core.models import ActivityLog
from production.models import BereidStand
from production.services import get_production_context
from production.services.bereide_stand import winkel_na_vastleggen, zet_winkel_na_vastleggen
from production.services.extra_opslaan import zet_extra
from products.services.availability import get_availability
from products.tests.test_services_prepared_layer import DONDERDAG, VRIJDAG, _Base


class ExtraNaVastleggenTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self._voorbeeld()
        get_availability(self.brood, VRIJDAG, self.tenant)  # eerste lezer legt vast

    def _cijfers(self, dag: date) -> tuple[int, int, int]:
        ctx = get_production_context(self.tenant, DONDERDAG, VRIJDAG)
        rijen = {p.product_id: p for c in ctx.categories for p in c.products}
        q = rijen[self.brood.pk].per_day[dag]
        return (q.order_qty, q.stock_qty, q.total)

    def _stand(self, dag: date) -> int:
        return BereidStand.objects.get(product=self.brood, verkoopdatum=dag).aantal

    def _zet(self, dag: date, aantal: int) -> None:
        zet_extra(self.tenant, dag, {self.brood.pk: aantal}, self.user)

    def test_meer_extra_verhoogt_het_totaal(self) -> None:
        self._zet(VRIJDAG, 10)
        self.assertEqual(self._cijfers(VRIJDAG), (14, 10, 24))
        self.assertEqual(self._stand(VRIJDAG), 24)

    def test_dezelfde_getoonde_waarde_verandert_niets(self) -> None:
        self._bestel(VRIJDAG, 2)
        self.assertEqual(self._cijfers(VRIJDAG), (16, 4, 20))
        voor = ActivityLog.objects.count()
        self._zet(VRIJDAG, 4)
        self.assertEqual(self._stand(VRIJDAG), 20)
        self.assertEqual(ActivityLog.objects.count(), voor)

    def test_extra_naar_nul_laat_alleen_de_bestellingen_over(self) -> None:
        self._bestel(VRIJDAG, 2)
        self._zet(VRIJDAG, 0)
        self.assertEqual(self._cijfers(VRIJDAG), (16, 0, 16))
        self.assertEqual(get_availability(self.brood, VRIJDAG, self.tenant), 2)  # leent donderdag

    def test_uitgeleende_dag_krijgt_haar_winkel_terug(self) -> None:
        self._bestel(VRIJDAG, 8)
        self.assertEqual(self._cijfers(DONDERDAG), (26, 2, 28))
        self._zet(DONDERDAG, 4)
        self.assertEqual(self._cijfers(DONDERDAG), (26, 4, 30))
        self.assertEqual(self._cijfers(VRIJDAG), (22, 0, 22))

    def test_product_zonder_stand_krijgt_er_een_van_besteld_plus_extra(self) -> None:
        ander = self._product("Nietgepland")
        self._bestel(VRIJDAG, 3, product=ander)
        zet_extra(self.tenant, VRIJDAG, {ander.pk: 5}, self.user)
        self.assertEqual(BereidStand.objects.get(product=ander, verkoopdatum=VRIJDAG).aantal, 8)
        self.assertEqual(get_availability(ander, VRIJDAG, self.tenant), 5)

    def test_dag_die_niet_vastligt_werkt_als_voorheen(self) -> None:
        zaterdag = date(2026, 5, 9)
        self._zet(zaterdag, 7)
        self.assertFalse(BereidStand.objects.filter(verkoopdatum=zaterdag).exists())
        with transaction.atomic():
            self.assertIsNone(winkel_na_vastleggen(self.tenant, zaterdag, [self.brood]))

    def test_winkel_na_vastleggen_geeft_wat_de_baklijst_toont(self) -> None:
        self._bestel(VRIJDAG, 2)
        with transaction.atomic():
            self.assertEqual(
                winkel_na_vastleggen(self.tenant, VRIJDAG, [self.brood]), {self.brood.pk: 4}
            )

    def test_stand_zakt_nooit_onder_nul(self) -> None:
        zet_winkel_na_vastleggen(self.tenant, self.brood, VRIJDAG, 6, -99)
        self.assertEqual(self._stand(VRIJDAG), 0)
