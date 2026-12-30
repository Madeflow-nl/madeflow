"""De baklijst na het vastleggen: het totaal ligt vast, de winkel-extra vangt late bestellingen op."""

from __future__ import annotations

from datetime import date

from production.dataclasses import DayQuantities
from production.models import WinkelBodem
from production.services import get_production_context
from products.tests.test_services_prepared_layer import DONDERDAG, VRIJDAG, _Base


class BaklijstNaVastleggenTests(_Base):
    def _dag(self, dag: date) -> DayQuantities:
        ctx = get_production_context(self.tenant, DONDERDAG, VRIJDAG)
        for categorie in ctx.categories:
            for product in categorie.products:
                if product.product_id == self.brood.pk:
                    return product.per_day[dag]
        raise AssertionError("brood niet in de baklijst")

    def _cijfers(self, dag: date) -> tuple[int, int, int]:
        q = self._dag(dag)
        return (q.order_qty, q.stock_qty, q.total)

    def test_late_bestelling_gaat_van_de_extra_af_en_het_totaal_blijft(self) -> None:
        self._voorbeeld()
        self.assertEqual(self._cijfers(VRIJDAG), (14, 6, 20))
        self._bestel(VRIJDAG, 2)
        self.assertEqual(self._cijfers(VRIJDAG), (16, 4, 20))
        self.assertEqual(self._cijfers(DONDERDAG), (26, 4, 30))

    def test_lenen_verschuift_het_totaal_tussen_de_dagen(self) -> None:
        self._voorbeeld()
        self._cijfers(VRIJDAG)  # eerste lezer legt vast
        self._bestel(VRIJDAG, 8)
        self.assertEqual(self._cijfers(VRIJDAG), (22, 0, 22))
        self.assertEqual(self._cijfers(DONDERDAG), (26, 2, 28))

    def test_kassaverkoop_blaast_een_vastgelegde_dag_niet_op(self) -> None:
        self._voorbeeld()
        self._cijfers(VRIJDAG)
        self._bestel(VRIJDAG, 3, status="completed", fulfilment_type="counter")
        self.assertEqual(self._cijfers(VRIJDAG), (14, 6, 20))

    def test_wacht_op_betaling_telt_niet_op_de_baklijst(self) -> None:
        self._voorbeeld()
        self._cijfers(VRIJDAG)
        self._bestel(VRIJDAG, 2, status="pending")
        self.assertEqual(self._cijfers(VRIJDAG), (14, 6, 20))

    def test_schakelaar_uit_rekent_als_voorheen(self) -> None:
        self._voorbeeld()
        self._cijfers(VRIJDAG)
        self._bestel(VRIJDAG, 2)
        self.tenant.bereiding_actief = False
        self.tenant.save(update_fields=["bereiding_actief"])
        self.assertEqual(self._cijfers(VRIJDAG), (16, 6, 22))

    def test_product_zonder_stand_rekent_als_voorheen(self) -> None:
        self._voorbeeld()
        self._cijfers(VRIJDAG)
        ander = self._product("Nietgepland")
        self._bestel(VRIJDAG, 3, product=ander)
        ctx = get_production_context(self.tenant, VRIJDAG, VRIJDAG)
        rijen = {p.product_id: p for c in ctx.categories for p in c.products}
        self.assertEqual(rijen[ander.pk].per_day[VRIJDAG].total, 3)

    def test_zonder_bodem_stijgt_het_totaal_niet_door_lenen(self) -> None:
        self._voorbeeld(bodem=None)
        self._cijfers(VRIJDAG)
        self.assertFalse(WinkelBodem.objects.exists())
        self.assertEqual(self._cijfers(DONDERDAG), (26, 4, 30))
