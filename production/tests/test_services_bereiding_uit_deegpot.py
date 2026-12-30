"""Bereidingsdagen volgen het weekschema van de deegpotten."""

from __future__ import annotations

from datetime import time

from django.core.exceptions import ValidationError

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from production.models import BereidingsGroep, BereidingsVerkoopdag, Weekdag
from production.services.bereiding_uit_deegpot import (
    deegpot_schema,
    volg_deegpotten,
    zet_vastlegtijd,
)
from products.models import DoughPool


def weekschema(bakdagen: dict[int, list[int]]) -> dict[str, dict[str, object]]:
    """Weekschema met keys "1".."7"; ``bakdagen`` is bakdag -> afhaaldagen (1 = maandag)."""
    return {
        str(dag): {
            "bakes": dag in bakdagen,
            "kilos": "50.000" if dag in bakdagen else "0",
            "serves": bakdagen.get(dag, []),
        }
        for dag in range(1, 8)
    }


class DeegpotBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])

    def _pot(
        self,
        naam: str,
        bakdagen: dict[int, list[int]],
        *,
        tenant: Tenant | None = None,
        is_active: bool = True,
    ) -> DoughPool:
        return DoughPool.objects.create(
            tenant=tenant or self.tenant,
            name=naam,
            bake_schedule=weekschema(bakdagen),
            is_active=is_active,
        )

    def _dagen(self, bakdag: int) -> list[int]:
        return sorted(
            BereidingsVerkoopdag.objects.filter(
                tenant=self.tenant, groep__bereidingsweekdag=bakdag
            ).values_list("weekdag", flat=True)
        )


class DeegpotSchemaTests(DeegpotBase):
    def test_schema_neemt_bakdagen_van_alle_actieve_potten(self) -> None:
        self._pot("Wit", {3: [4, 5], 5: [6, 7]})
        self._pot("Sportif", {5: [6, 7]})
        self.assertEqual(
            deegpot_schema(self.tenant),
            {
                Weekdag.WOENSDAG: {Weekdag.DONDERDAG, Weekdag.VRIJDAG},
                Weekdag.VRIJDAG: {Weekdag.ZATERDAG, Weekdag.ZONDAG},
            },
        )

    def test_zonder_vlag_of_zonder_pot_blijft_het_handwerk(self) -> None:
        self.assertIsNone(deegpot_schema(self.tenant))
        self._pot("Wit", {5: [6, 7]})
        self.tenant.dough_pool_enabled = False
        self.assertIsNone(deegpot_schema(self.tenant))

    def test_uitgezette_pot_en_andere_bakkerij_tellen_niet(self) -> None:
        self._pot("Uit", {1: [2]}, is_active=False)
        self._pot("Vreemd", {1: [2]}, tenant=self.other_tenant)
        self.assertIsNone(deegpot_schema(self.tenant))

    def test_bijbak_laat_de_dag_bij_de_grootste_bak(self) -> None:
        self._pot("Wit", {5: [6, 7], 6: [7]})
        self.assertEqual(
            deegpot_schema(self.tenant),
            {Weekdag.VRIJDAG: {Weekdag.ZATERDAG, Weekdag.ZONDAG}},
        )


class VolgDeegpottenTests(DeegpotBase):
    def test_maakt_groepen_met_standaard_zes_uur(self) -> None:
        self._pot("Wit", {3: [4, 5], 5: [6, 7]})
        self.assertTrue(volg_deegpotten(self.tenant))
        self.assertEqual(self._dagen(Weekdag.WOENSDAG), [Weekdag.DONDERDAG, Weekdag.VRIJDAG])
        self.assertEqual(self._dagen(Weekdag.VRIJDAG), [Weekdag.ZATERDAG, Weekdag.ZONDAG])
        groep = BereidingsGroep.objects.get(tenant=self.tenant, bereidingsweekdag=Weekdag.VRIJDAG)
        self.assertEqual(groep.vastlegtijd, time(6, 0))
        self.assertFalse(volg_deegpotten(self.tenant))

    def test_gewijzigd_schema_verplaatst_de_dag_en_houdt_het_tijdstip(self) -> None:
        pot = self._pot("Wit", {5: [6, 7]})
        zet_vastlegtijd(self.tenant, Weekdag.VRIJDAG, time(5, 30))
        pot.bake_schedule = weekschema({5: [6], 6: [7]})
        pot.save()
        self.assertTrue(volg_deegpotten(self.tenant))
        self.assertEqual(self._dagen(Weekdag.VRIJDAG), [Weekdag.ZATERDAG])
        self.assertEqual(self._dagen(Weekdag.ZATERDAG), [Weekdag.ZONDAG])
        groep = BereidingsGroep.objects.get(tenant=self.tenant, bereidingsweekdag=Weekdag.VRIJDAG)
        self.assertEqual(groep.vastlegtijd, time(5, 30))

    def test_zonder_deegpotten_blijven_handmatige_groepen_staan(self) -> None:
        groep = BereidingsGroep.objects.create(
            tenant=self.tenant, bereidingsweekdag=Weekdag.MAANDAG
        )
        BereidingsVerkoopdag.objects.create(
            tenant=self.tenant, groep=groep, weekdag=Weekdag.DINSDAG
        )
        self.assertFalse(volg_deegpotten(self.tenant))
        self.assertEqual(self._dagen(Weekdag.MAANDAG), [Weekdag.DINSDAG])

    def test_raakt_de_andere_bakkerij_niet(self) -> None:
        self._pot("Wit", {5: [6, 7]})
        volg_deegpotten(self.tenant)
        self.assertFalse(BereidingsGroep.objects.filter(tenant=self.other_tenant).exists())


class ZetVastlegtijdTests(DeegpotBase):
    def test_weigert_een_dag_zonder_deeg(self) -> None:
        self._pot("Wit", {5: [6, 7]})
        with self.assertRaises(ValidationError):
            zet_vastlegtijd(self.tenant, Weekdag.MAANDAG, time(6, 0))


class VastlegrondeTests(DeegpotBase):
    def test_ronde_neemt_de_dagen_uit_de_deegpot_over(self) -> None:
        from production.services.bereide_stand import leg_openstaande_vast

        self.tenant.bereiding_actief = True
        self.tenant.save(update_fields=["bereiding_actief"])
        self._pot("Wit", {5: [6, 7]})
        leg_openstaande_vast()
        self.assertEqual(self._dagen(Weekdag.VRIJDAG), [Weekdag.ZATERDAG, Weekdag.ZONDAG])
