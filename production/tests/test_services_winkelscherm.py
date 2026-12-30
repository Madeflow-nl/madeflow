"""De gegevens voor het scherm "Winkelvoorraad nu"."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from orders.models import PickupLocation
from orders.services.winkel_open import zet_winkellocatie
from production.services.winkelscherm import winkelscherm
from products.tests.test_services_prepared_layer import DONDERDAG, VRIJDAG, WOENSDAG, _Base

AMS = ZoneInfo("Europe/Amsterdam")
DICHT = {"open": False, "from": "", "until": ""}
SCHEMA = {
    str(d): ({"open": True, "from": "08:00", "until": "13:00"} if d >= 4 else DICHT)
    for d in range(1, 8)
}


class WinkelschermTests(_Base):
    def test_zonder_winkel_en_zonder_plan_een_leeg_scherm(self) -> None:
        scherm = winkelscherm(self.tenant)
        self.assertEqual(scherm["dag"], WOENSDAG.isoformat())
        self.assertEqual(scherm["broden"], [])
        self.assertEqual(scherm["bereidingen"], [])
        self.assertEqual(scherm["winkel"]["aangewezen"], False)
        self.assertEqual(scherm["winkel"]["open"], False)
        self.assertIs(scherm["wekker_gemeld"], False)

    def test_broden_van_vandaag_met_ligt_gereserveerd_en_vrij(self) -> None:
        self._extra(WOENSDAG, 6)
        self._bestel(WOENSDAG, 4, status="ready_pickup")
        self._bestel(WOENSDAG, 2, status="completed", fulfilment_type="counter")
        (brood,) = winkelscherm(self.tenant)["broden"]
        self.assertEqual(
            brood,
            {
                "product_id": self.brood.pk,
                "naam": "Proefbrood",
                "gepland": 10,
                "gebakken": 10,
                "gemeld": False,
                "verkocht": 2,
                "gereserveerd": 4,
                "gecorrigeerd": 0,
                "afgeboekt": 0,
                "ligt_er": 8,
                "vrij": 4,
            },
        )

    def test_bereiding_die_vastligt_toont_de_verkoopdagen(self) -> None:
        self._voorbeeld()
        (bereiding,) = winkelscherm(self.tenant)["bereidingen"]
        self.assertEqual(bereiding["bereidingsdatum"], WOENSDAG.isoformat())
        donderdag, vrijdag = bereiding["dagen"]
        self.assertEqual(
            (donderdag["datum"], donderdag["weekdag"]), (DONDERDAG.isoformat(), "donderdag")
        )
        self.assertEqual(
            vrijdag["broden"],
            [
                {
                    "product_id": self.brood.pk,
                    "naam": "Proefbrood",
                    "totaal": 20,
                    "besteld": 14,
                    "extra": 6,
                    "bodem": 2,
                }
            ],
        )

    def test_bereiding_verrekent_lenen(self) -> None:
        self._voorbeeld()
        winkelscherm(self.tenant)  # eerste lezer legt vast
        self._bestel(VRIJDAG, 8)
        donderdag, vrijdag = winkelscherm(self.tenant)["bereidingen"][0]["dagen"]
        self.assertEqual(
            (donderdag["broden"][0]["totaal"], donderdag["broden"][0]["extra"]), (28, 2)
        )
        self.assertEqual((vrijdag["broden"][0]["totaal"], vrijdag["broden"][0]["extra"]), (22, 0))

    def test_winkel_open_met_tijden(self) -> None:
        winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Proefwinkel", opening_schedule=SCHEMA
        )
        zet_winkellocatie(self.tenant, winkel)
        donderdagochtend = datetime(2026, 5, 7, 10, 42, tzinfo=AMS)
        scherm = winkelscherm(self.tenant, nu=donderdagochtend)
        self.assertEqual(
            scherm["winkel"],
            {
                "aangewezen": True,
                "naam": "Proefwinkel",
                "open": True,
                "opent_om": "08:00",
                "sluit_om": "13:00",
            },
        )
        self.assertEqual(scherm["dag"], DONDERDAG.isoformat())
        self.assertEqual(scherm["bijgewerkt"], "2026-05-07T10:42:00+02:00")

    def test_andere_tenant_ziet_niets_van_deze(self) -> None:
        self._voorbeeld()
        self._extra(WOENSDAG, 6)
        scherm = winkelscherm(self.other_tenant)
        self.assertEqual((scherm["broden"], scherm["bereidingen"]), ([], []))

    def test_wekker_gemeld_zodra_een_brood_een_bak_heeft(self) -> None:
        from datetime import datetime as dt

        from production.services.gemelde_bak import meld_bak

        self._extra(WOENSDAG, 6)
        moment = dt(2026, 5, 6, 6, 0, tzinfo=AMS)
        meld_bak(
            self.tenant,
            product_id=self.brood.pk,
            aantal=5,
            afgerond_op=moment,
            bak_id="bak-0001-abcdef",
            nu=moment,
        )
        scherm = winkelscherm(self.tenant)
        self.assertIs(scherm["wekker_gemeld"], True)
        (brood,) = scherm["broden"]
        self.assertEqual((brood["gepland"], brood["gebakken"], brood["gemeld"]), (6, 5, True))
