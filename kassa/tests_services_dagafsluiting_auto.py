"""Automatische dagafsluiting: het vrije restant na sluitingstijd wordt derving."""

from __future__ import annotations

from datetime import date, datetime
from io import StringIO
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.management import call_command

from core.models import ActivityLog
from kassa.models import Leftover
from kassa.services.dagafsluiting_auto import sluit_alle_dagen_automatisch, sluit_dag_automatisch
from kassa.services.derving import derving_per_product
from kassa.services.leftover import set_leftover
from orders.models import PickupLocation
from orders.services.winkel_open import zet_winkellocatie
from production.services.winkelstand import winkelstand
from products.tests.test_services_prepared_layer import _Base

AMS = ZoneInfo("Europe/Amsterdam")
ZATERDAG = date(2026, 5, 9)
DICHT = {"open": False, "from": "", "until": ""}
SCHEMA = {
    str(d): ({"open": True, "from": "08:00", "until": "13:00"} if d >= 4 else DICHT)
    for d in range(1, 8)
}


def _om(uur: int, minuut: int = 0, dag: int = 9) -> datetime:
    return datetime(2026, 5, dag, uur, minuut, tzinfo=AMS)


class DagafsluitingAutoTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Proefwinkel", opening_schedule=SCHEMA
        )
        zet_winkellocatie(self.tenant, self.winkel)
        self._extra(ZATERDAG, 10)
        self._bestel(ZATERDAG, 4, status="completed", fulfilment_type="counter")
        self._bestel(ZATERDAG, 2, status="ready_pickup")  # ligt klaar, niet opgehaald

    def _over(self) -> int | None:
        return (
            Leftover.objects.filter(tenant=self.tenant, date=ZATERDAG, product=self.brood)
            .values_list("aantal_over", flat=True)
            .first()
        )

    def test_een_uur_na_sluiting_wordt_het_vrije_restant_derving(self) -> None:
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 0)), 1)
        self.assertEqual(
            self._over(), 6
        )  # 12 gebakken (2 besteld, 10 extra), 4 verkocht, 2 gereserveerd
        self.assertEqual(
            derving_per_product(tenant=self.tenant, van=ZATERDAG, tot=ZATERDAG), {self.brood.pk: 6}
        )
        (regel,) = winkelstand(self.tenant, ZATERDAG)
        self.assertEqual((regel.afgeboekt, regel.ligt_er, regel.vrij), (6, 2, 0))

    def test_voor_sluiting_en_binnen_de_marge_gebeurt_er_niets(self) -> None:
        for moment in (_om(12, 59), _om(13, 0), _om(13, 59)):
            with self.subTest(moment=moment):
                self.assertEqual(sluit_dag_automatisch(self.tenant, moment), 0)
        self.assertIsNone(self._over())

    def test_tweede_run_boekt_niets_opnieuw(self) -> None:
        sluit_dag_automatisch(self.tenant, _om(14, 0))
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 30)), 0)
        self.assertEqual(Leftover.objects.count(), 1)

    def test_handmatige_dagafsluiting_wint(self) -> None:
        set_leftover(
            tenant=self.tenant, product=self.brood, aantal_over=1, actor=self.user, on_date=ZATERDAG
        )
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 0)), 0)
        self.assertEqual(self._over(), 1)

    def test_dag_waarop_de_winkel_dicht_is_wordt_overgeslagen(self) -> None:
        self._extra(date(2026, 5, 12), 5)  # dinsdag
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 0, dag=12)), 0)

    def test_zonder_winkel_of_met_de_schakelaar_uit_gebeurt_er_niets(self) -> None:
        zet_winkellocatie(self.tenant, None)
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 0)), 0)
        zet_winkellocatie(self.tenant, self.winkel)
        self.tenant.bereiding_actief = False
        self.tenant.save(update_fields=["bereiding_actief"])
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 0)), 0)
        self.assertIsNone(self._over())

    def test_negatieve_stand_boekt_geen_derving(self) -> None:
        self._bestel(ZATERDAG, 11, status="completed", fulfilment_type="counter")
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 0)), 0)
        self.assertIsNone(self._over())

    def test_artikel_met_eigen_voorraad_doet_niet_mee(self) -> None:
        self.brood.houd_voorraad = True
        self.brood.save(update_fields=["houd_voorraad"])
        self.assertEqual(sluit_dag_automatisch(self.tenant, _om(14, 0)), 0)

    def test_boeking_komt_in_het_logboek_zonder_medewerker(self) -> None:
        sluit_dag_automatisch(self.tenant, _om(14, 0))
        log = ActivityLog.objects.get(tenant=self.tenant, action="derving_automatisch")
        self.assertIsNone(log.actor)
        self.assertEqual(log.changes, {"aantal_over": 6})

    def test_alle_bakkerijen_met_de_winkelpot_aan_komen_aan_de_beurt(self) -> None:
        self.assertEqual(sluit_alle_dagen_automatisch(_om(14, 0)), 1)
        self.assertFalse(Leftover.objects.filter(tenant=self.other_tenant).exists())

    def test_commando_roept_de_service_aan(self) -> None:
        uit = StringIO()
        with mock.patch(
            "kassa.management.commands.sluit_winkeldag.sluit_alle_dagen_automatisch",
            return_value=3,
        ) as service:
            call_command("sluit_winkeldag", stdout=uit)
        service.assert_called_once_with()
        self.assertIn("Derving geboekt voor producten: 3", uit.getvalue())
