"""Winkelstand: ligt er, gereserveerd en vrij per brood."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError

from core.models import ActivityLog
from kassa.services.derving import derving_per_product
from production.models import CorrectieRichting, StockCorrection
from production.services.winkelstand import WinkelRegel, corrigeer_winkelstand, winkelstand
from products.services.availability import get_availability
from products.tests.test_services_prepared_layer import DONDERDAG, VRIJDAG, _Base

ZATERDAG = date(2026, 5, 9)  # buiten de bereidingsgroep


class WinkelstandTests(_Base):
    def _regel(self, dag: date, product_id: int | None = None) -> WinkelRegel:
        for regel in winkelstand(self.tenant, dag):
            if regel.product_id == (product_id or self.brood.pk):
                return regel
        raise AssertionError("brood niet in de winkelstand")

    def test_voorbeeld_uit_de_mockup(self) -> None:
        # 36 gebakken (30 besteld, 6 extra), 22 de deur uit, 6 ligt klaar: 14 ligt er, 8 vrij.
        self._extra(ZATERDAG, 6)
        self._bestel(ZATERDAG, 12, status="completed")
        self._bestel(ZATERDAG, 12, status="completed")
        self._bestel(ZATERDAG, 4, status="ready_pickup")
        self._bestel(ZATERDAG, 2, status="processing")
        self._bestel(ZATERDAG, 0 + 1, status="completed", fulfilment_type="counter")
        self._bestel(ZATERDAG, 0 + 1, status="completed", fulfilment_type="counter")
        regel = self._regel(ZATERDAG)
        self.assertEqual(
            (regel.gebakken, regel.verkocht, regel.gereserveerd, regel.ligt_er, regel.vrij),
            (36, 26, 6, 10, 4),
        )

    def test_kassaverkoop_hoogt_het_plan_niet_op(self) -> None:
        self._bestel(ZATERDAG, 10)
        self._extra(ZATERDAG, 5)
        self._bestel(ZATERDAG, 3, status="completed", fulfilment_type="counter")
        regel = self._regel(ZATERDAG)
        self.assertEqual((regel.gebakken, regel.ligt_er, regel.vrij), (15, 12, 2))

    def test_meer_verkocht_dan_gebakken_komt_door_als_negatief(self) -> None:
        self._extra(ZATERDAG, 2)
        self._bestel(ZATERDAG, 3, status="completed", fulfilment_type="counter")
        self.assertEqual(self._regel(ZATERDAG).vrij, -1)

    def test_vastgelegde_dag_gebruikt_het_vastgelegde_totaal(self) -> None:
        self._voorbeeld()
        get_availability(self.brood, VRIJDAG, self.tenant)  # eerste lezer legt vast
        self._bestel(VRIJDAG, 8)  # leent 2 van donderdag
        self.assertEqual(self._regel(DONDERDAG).gebakken, 28)
        self.assertEqual(self._regel(VRIJDAG).gebakken, 22)

    def test_andere_dagen_en_geannuleerd_tellen_niet(self) -> None:
        self._extra(ZATERDAG, 5)
        self._bestel(date(2026, 5, 10), 4)
        self._bestel(ZATERDAG, 2, status="cancelled")
        self._bestel(ZATERDAG, 1, status="pending")
        regel = self._regel(ZATERDAG)
        self.assertEqual((regel.gebakken, regel.verkocht, regel.gereserveerd), (5, 0, 0))

    def test_alleen_broden_met_een_plan(self) -> None:
        mes = self._product("Mes")
        self._bestel(ZATERDAG, 1, product=mes, status="completed", fulfilment_type="counter")
        self._extra(ZATERDAG, 5)
        self.assertEqual(
            [r.product_id for r in winkelstand(self.tenant, ZATERDAG)], [self.brood.pk]
        )

    def test_andere_tenant_blijft_buiten_beeld(self) -> None:
        vreemd = self._product("Vreemd", self.other_tenant)
        self._extra(ZATERDAG, 5, vreemd)
        self._bestel(ZATERDAG, 2, product=vreemd)
        self.assertEqual(winkelstand(self.tenant, ZATERDAG), [])
        self.assertEqual(len(winkelstand(self.other_tenant, ZATERDAG)), 1)

    def test_vast_aantal_queries_ongeacht_het_aantal_broden(self) -> None:
        for i in range(8):
            brood = self._product(f"Brood {i}")
            self._extra(ZATERDAG, 3, brood)
            self._bestel(ZATERDAG, 1, product=brood)
        # bestellingen, online vastgelegd, extra, bereidingsgroep, gemelde bakken,
        # voorraad-maakartikelen, producten, tellingen, afgeboekt
        with self.assertNumQueries(9):
            self.assertEqual(len(winkelstand(self.tenant, ZATERDAG)), 8)


class CorrigeerWinkelstandTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self._extra(ZATERDAG, 10)
        self._bestel(ZATERDAG, 3, status="completed", fulfilment_type="counter")
        self._bestel(ZATERDAG, 2, status="ready_pickup")

    def _regel(self) -> WinkelRegel:
        (regel,) = winkelstand(self.tenant, ZATERDAG)
        return regel

    def test_minder_geteld_is_derving_en_de_stand_volgt(self) -> None:
        self.assertEqual((self._regel().ligt_er, self._regel().vrij), (9, 7))
        correctie = corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, 7, actor=self.user)
        self.assertEqual(
            (correctie.geschatte_stand, correctie.verschil, correctie.richting),
            (9, -2, CorrectieRichting.DERVING),
        )
        self.assertEqual((self._regel().ligt_er, self._regel().vrij), (7, 5))
        derving = derving_per_product(tenant=self.tenant, van=ZATERDAG, tot=ZATERDAG)
        self.assertEqual(derving[self.brood.pk], 2)

    def test_meer_geteld_is_bijgemaakt_en_geen_derving(self) -> None:
        correctie = corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, 12, actor=self.user)
        self.assertEqual(correctie.richting, CorrectieRichting.BIJGEMAAKT)
        self.assertEqual(self._regel().ligt_er, 12)
        self.assertEqual(derving_per_product(tenant=self.tenant, van=ZATERDAG, tot=ZATERDAG), {})

    def test_tweede_telling_rekent_vanaf_de_eerste(self) -> None:
        corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, 7, actor=self.user)
        self._bestel(ZATERDAG, 1, status="completed", fulfilment_type="counter")
        self.assertEqual(self._regel().ligt_er, 6)
        corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, 6, actor=self.user)
        self.assertEqual(self._regel().ligt_er, 6)
        self.assertEqual(StockCorrection.objects.count(), 2)

    def test_telling_geldt_alleen_die_dag(self) -> None:
        zondag = date(2026, 5, 10)
        self._extra(zondag, 4)
        corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, 7, actor=self.user)
        (regel,) = winkelstand(self.tenant, zondag)
        self.assertEqual((regel.gecorrigeerd, regel.ligt_er), (0, 4))

    def test_telling_komt_in_het_logboek(self) -> None:
        corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, 7, actor=self.user)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="voorraad_gecorrigeerd").get()
        self.assertEqual(log.changes, {"ligt_er": {"old": 9, "new": 7}})

    def test_weigert_product_van_andere_tenant(self) -> None:
        vreemd = self._product("Vreemd", self.other_tenant)
        with self.assertRaises(ValidationError):
            corrigeer_winkelstand(self.tenant, vreemd, ZATERDAG, 1)

    def test_weigert_negatief_en_brood_buiten_de_baklijst(self) -> None:
        with self.assertRaises(ValidationError):
            corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, -1)
        with self.assertRaises(ValidationError):
            corrigeer_winkelstand(self.tenant, self._product("Nietgepland"), ZATERDAG, 1)
        self.assertFalse(StockCorrection.objects.exists())

    def test_weigert_artikel_met_eigen_voorraad(self) -> None:
        self.brood.houd_voorraad = True
        self.brood.save(update_fields=["houd_voorraad"])
        with self.assertRaises(ValidationError):
            corrigeer_winkelstand(self.tenant, self.brood, ZATERDAG, 1)


class WinkelstandMetGemeldeBakTests(_Base):
    def _meld(self, product_id: int, aantal: int, bak_id: str) -> None:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from production.services.gemelde_bak import meld_bak

        moment = datetime(2026, 5, 9, 6, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
        meld_bak(
            self.tenant,
            product_id=product_id,
            aantal=aantal,
            afgerond_op=moment,
            bak_id=bak_id,
            nu=moment,
        )

    def _regel(self, product_id: int) -> WinkelRegel:
        return next(r for r in winkelstand(self.tenant, ZATERDAG) if r.product_id == product_id)

    def test_zonder_melding_telt_het_plan(self) -> None:
        self._extra(ZATERDAG, 35)
        regel = self._regel(self.brood.pk)
        self.assertEqual((regel.gepland, regel.gebakken, regel.gemeld), (35, 35, False))

    def test_met_melding_telt_wat_er_echt_gebakken_is(self) -> None:
        self._extra(ZATERDAG, 35)
        self._meld(self.brood.pk, 18, "bak-0001-abcdef")
        self._meld(self.brood.pk, 18, "bak-0002-abcdef")
        self._bestel(ZATERDAG, 4, status="completed", fulfilment_type="counter")
        regel = self._regel(self.brood.pk)
        self.assertEqual(
            (regel.gepland, regel.gebakken, regel.gemeld, regel.ligt_er), (35, 36, True, 32)
        )

    def test_melding_geldt_per_brood(self) -> None:
        rogge = self._product("Proefrogge")
        self._extra(ZATERDAG, 7)
        self._extra(ZATERDAG, 7, rogge)
        self._meld(rogge.pk, 5, "bak-0003-abcdef")
        self.assertEqual(
            (self._regel(self.brood.pk).gebakken, self._regel(self.brood.pk).gemeld), (7, False)
        )
        self.assertEqual((self._regel(rogge.pk).gebakken, self._regel(rogge.pk).gemeld), (5, True))

    def test_gebakken_zonder_plan_staat_er_ook_bij(self) -> None:
        self._meld(self.brood.pk, 3, "bak-0004-abcdef")
        regel = self._regel(self.brood.pk)
        self.assertEqual((regel.gepland, regel.gebakken, regel.vrij), (0, 3, 3))

    def test_melding_van_een_andere_dag_telt_niet(self) -> None:
        self._extra(date(2026, 5, 10), 4)
        self._meld(self.brood.pk, 9, "bak-0005-abcdef")
        (regel,) = winkelstand(self.tenant, date(2026, 5, 10))
        self.assertEqual((regel.gebakken, regel.gemeld), (4, False))
