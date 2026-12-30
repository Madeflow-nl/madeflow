"""De winkellocatie en of de winkel nu open is."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation
from orders.services.winkel_open import (
    winkel_status,
    winkellocatie,
    zet_winkellocatie,
)

AMS = ZoneInfo("Europe/Amsterdam")
DICHT = {"open": False, "from": "", "until": ""}
OCHTEND = {"open": True, "from": "08:00", "until": "13:00"}
# Donderdag tot en met zondag open van 08:00 tot 13:00.
SCHEMA = {str(d): (OCHTEND if d >= 4 else DICHT) for d in range(1, 8)}


def _op(dag: int, uur: int, minuut: int = 0) -> datetime:
    return datetime(2026, 11, dag, uur, minuut, tzinfo=AMS)  # 5 nov 2026 is een donderdag


class WinkelOpenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Proefwinkel", opening_schedule=SCHEMA
        )
        self.markt = PickupLocation.objects.create(tenant=self.tenant, name="Proefmarkt")
        self.vreemd = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Vreemd", opening_schedule=SCHEMA
        )

    def test_zonder_aangewezen_winkel_altijd_dicht(self) -> None:
        self.assertIsNone(winkellocatie(self.tenant))
        self.assertEqual(winkel_status(self.tenant, _op(5, 10)).open, False)

    def test_open_binnen_de_tijden_en_dicht_erbuiten(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        self.assertTrue(winkel_status(self.tenant, _op(5, 8)).open)
        self.assertTrue(winkel_status(self.tenant, _op(5, 12, 59)).open)
        self.assertFalse(winkel_status(self.tenant, _op(5, 7, 59)).open)
        self.assertFalse(winkel_status(self.tenant, _op(5, 13)).open)

    def test_dag_waarop_de_winkel_dicht_is(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        status = winkel_status(self.tenant, _op(4, 10))  # woensdag
        self.assertFalse(status.open)
        self.assertIsNone(status.sluit_om)

    def test_extra_open_dag_maakt_de_winkel_open_met_de_tijden_van_die_dag(self) -> None:
        # Woensdag 4 november is volgens het weekschema dicht; als extra dag is hij open.
        self.winkel.extra_open_days = {"2026-11-04": {"from": "09:00", "until": "12:00"}}
        self.winkel.save(update_fields=["extra_open_days"])
        zet_winkellocatie(self.tenant, self.winkel)

        status = winkel_status(self.tenant, _op(4, 10))
        self.assertTrue(status.open)
        self.assertEqual((status.opent_om, status.sluit_om), (time(9, 0), time(12, 0)))
        self.assertFalse(winkel_status(self.tenant, _op(4, 12)).open)  # na sluitingstijd
        self.assertFalse(winkel_status(self.tenant, _op(11, 10)).open)  # andere woensdag

    def test_extra_open_dag_verandert_een_gewone_open_dag_niet(self) -> None:
        self.winkel.extra_open_days = {"2026-11-05": {"from": "09:00", "until": "10:00"}}
        self.winkel.save(update_fields=["extra_open_days"])
        zet_winkellocatie(self.tenant, self.winkel)

        status = winkel_status(self.tenant, _op(5, 12))  # donderdag, weekschema 08:00-13:00
        self.assertTrue(status.open)
        self.assertEqual(status.sluit_om, time(13, 0))

    def test_status_geeft_de_tijden_van_vandaag(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        status = winkel_status(self.tenant, _op(7, 9))
        self.assertEqual((status.opent_om, status.sluit_om), (time(8, 0), time(13, 0)))
        self.assertEqual(status.locatie, self.winkel)

    def test_tijd_wordt_in_de_lokale_tijdzone_gelezen(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        utc = datetime(2026, 11, 5, 7, 30, tzinfo=ZoneInfo("UTC"))  # 08:30 in Amsterdam
        self.assertTrue(winkel_status(self.tenant, utc).open)

    def test_winkel_zonder_schema_is_dicht(self) -> None:
        zet_winkellocatie(self.tenant, self.markt)
        self.assertFalse(winkel_status(self.tenant, _op(5, 10)).open)

    def test_inactieve_winkel_telt_niet(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        PickupLocation.objects.filter(pk=self.winkel.pk).update(is_active=False)
        self.assertFalse(winkel_status(self.tenant, _op(5, 10)).open)

    def test_een_nieuwe_winkel_vervangt_de_oude(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        zet_winkellocatie(self.tenant, self.markt)
        self.assertEqual(winkellocatie(self.tenant), self.markt)
        self.assertEqual(PickupLocation.objects.filter(is_winkel=True).count(), 1)
        zet_winkellocatie(self.tenant, None)
        self.assertIsNone(winkellocatie(self.tenant))

    def test_locatie_van_andere_tenant_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            zet_winkellocatie(self.tenant, self.vreemd)
        self.assertFalse(PickupLocation.objects.filter(is_winkel=True).exists())

    def test_database_staat_maar_een_winkel_per_tenant_toe(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PickupLocation.objects.filter(pk=self.markt.pk).update(is_winkel=True)

    def test_elke_tenant_heeft_een_eigen_winkel(self) -> None:
        zet_winkellocatie(self.tenant, self.winkel)
        zet_winkellocatie(self.other_tenant, self.vreemd)
        self.assertEqual(winkellocatie(self.other_tenant), self.vreemd)
