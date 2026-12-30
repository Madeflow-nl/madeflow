"""Dag-API en baklijst tellen interne bestellingen (eigen verkooppunt) apart van besteld.

Woensdag 6 mei 2026 is bevroren, na het vastlegmoment: donderdag en vrijdag
liggen vast, zaterdag niet.
"""

from __future__ import annotations

from datetime import date

from django.db import connection
from django.test.utils import CaptureQueriesContext

from orders.models import OrderCreatedVia, PickupLocation
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis
from production.dataclasses import DayQuantities, PuntAantal
from production.services import get_production_context
from production.services.bestellers import bestellers_voor
from production.views import _build_dag_response
from products.tests.test_services_prepared_layer import VRIJDAG


class _Basis(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Teststad", is_eigen_verkooppunt=True
        )

    def _dag(self, dag: date) -> DayQuantities:
        ctx = get_production_context(self.tenant, dag, dag)
        for categorie in ctx.categories:
            for product in categorie.products:
                if product.product_id == self.brood.pk:
                    return product.per_day[dag]
        raise AssertionError("brood niet in de baklijst")

    def _api_rij(self, dag: date) -> dict:  # type: ignore[type-arg]
        antwoord = _build_dag_response(self.tenant, dag)
        for categorie in antwoord["categories"]:
            for product in categorie["products"]:
                if product["product_id"] == self.brood.pk:
                    return dict(product)
        raise AssertionError("brood niet in de dag-API")


class DagApiInternTests(_Basis):
    def test_besteld_zonder_intern_en_per_punt_apart(self) -> None:
        self._bestel(ZATERDAG, 3)
        self._extra(ZATERDAG, 2)
        self._maak(ZATERDAG, 5)
        self._maak(ZATERDAG, 1)
        self._maak(ZATERDAG, 4, punt=self.winkel)

        rij = self._api_rij(ZATERDAG)

        self.assertEqual(rij["besteld"], 3)
        self.assertEqual(rij["extra"], 2)
        self.assertEqual(rij["intern"], 10)
        self.assertEqual(
            rij["punten"],
            [{"naam": "Markt Teststad", "aantal": 6}, {"naam": "Winkel Teststad", "aantal": 4}],
        )
        self.assertEqual(rij["totaal"], rij["besteld"] + rij["extra"] + rij["intern"])

    def test_zonder_interne_bestelling_leeg(self) -> None:
        self._bestel(ZATERDAG, 3)
        rij = self._api_rij(ZATERDAG)
        self.assertEqual((rij["besteld"], rij["intern"], rij["punten"]), (3, 0, []))

    def test_baklijst_houdt_alles_besteld_voor_oven_en_pdf(self) -> None:
        self._bestel(ZATERDAG, 3)
        self._maak(ZATERDAG, 5)
        dq = self._dag(ZATERDAG)
        self.assertEqual((dq.order_qty, dq.intern_qty, dq.total), (8, 5, 8))
        self.assertEqual(dq.klant_qty, 3)
        self.assertEqual(dq.intern_per_punt, (PuntAantal(naam="Markt Teststad", aantal=5),))

    def test_nieuwe_puntnaam_telt_niet_de_oude_klantnaam(self) -> None:
        self._maak(ZATERDAG, 2)
        self.punt.name = "Markt Nieuwstad"
        self.punt.save(update_fields=["name"])
        self.assertEqual(
            self._api_rij(ZATERDAG)["punten"], [{"naam": "Markt Nieuwstad", "aantal": 2}]
        )

    def test_met_bereide_stand_blijft_het_totaal_de_stand(self) -> None:
        self._voorbeeld()  # vrijdag 14 besteld + 6 extra = 20
        self.assertEqual(self._dag(VRIJDAG).total, 20)  # eerste lezer legt vast
        self._maak(VRIJDAG, 2)

        rij = self._api_rij(VRIJDAG)

        self.assertEqual(
            (rij["besteld"], rij["intern"], rij["extra"], rij["totaal"]), (14, 2, 4, 20)
        )

    def test_interne_order_van_andere_tenant_lekt_niet(self) -> None:
        ander_punt = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Markt Elders", is_eigen_verkooppunt=True
        )
        ander_brood = self._product("Testbrood", tenant=self.other_tenant)
        # Rechtstreeks opgeslagen interne order bij tenant B: het gaat om de leesscope.
        order = self._bestel(ZATERDAG, 7, product=ander_brood)
        order.created_via = OrderCreatedVia.INTERN
        order.pickup_location = ander_punt
        order.save(update_fields=["created_via", "pickup_location"])
        self._maak(ZATERDAG, 1)

        rij = self._api_rij(ZATERDAG)
        self.assertEqual(
            (rij["intern"], rij["punten"]), (1, [{"naam": "Markt Teststad", "aantal": 1}])
        )
        alle_namen = [
            p["name"]
            for c in _build_dag_response(self.tenant, ZATERDAG)["categories"]
            for p in c["products"]
        ]
        self.assertNotIn("Testbrood", alle_namen)

    def test_query_aantal_stijgt_niet_door_interne_bestellingen(self) -> None:
        self._bestel(ZATERDAG, 3)
        with CaptureQueriesContext(connection) as zonder:
            _build_dag_response(self.tenant, ZATERDAG)
        self._maak(ZATERDAG, 5)
        self._maak(ZATERDAG, 4, punt=self.winkel)
        with CaptureQueriesContext(connection) as met:
            _build_dag_response(self.tenant, ZATERDAG)
        self.assertEqual(len(met), len(zonder))
        # Baseline gemeten op 1b68c7c1e (vóór VP-3a) met dezelfde opzet: 14.
        self.assertEqual(len(met), 14)


class BestellersInternTests(_Basis):
    def test_toont_puntnaam_en_merkteken(self) -> None:
        self._bestel(ZATERDAG, 3)
        self._maak(ZATERDAG, 5)
        self.punt.name = "Markt Nieuwstad"
        self.punt.save(update_fields=["name"])

        lijst = bestellers_voor(self.tenant, self.brood, ZATERDAG)

        intern = [b for b in lijst if b.intern]
        self.assertEqual([(b.klant, b.aantal) for b in intern], [("Markt Nieuwstad", 5)])
        self.assertEqual(sum(b.aantal for b in lijst), self._dag(ZATERDAG).order_qty)
        self.assertFalse(any(b.intern for b in lijst if b.klant != "Markt Nieuwstad"))


class BuitenDeegTests(_Basis):
    def test_meer_dan_het_deeg_geeft_buiten_deeg(self) -> None:
        self._voorbeeld(bodem=None)  # vrijdag 14 besteld + 6 extra = 20, geen lenen
        self.assertEqual(self._dag(VRIJDAG).total, 20)  # eerste lezer legt vast
        self._maak(VRIJDAG, 9)

        rij = self._api_rij(VRIJDAG)

        # 6 uit de extra, 3 bakt de bakker er zelf bij; het totaal volgt wat besteld is.
        self.assertEqual(
            (rij["besteld"], rij["intern"], rij["extra"], rij["buiten_deeg"], rij["totaal"]),
            (14, 9, 0, 3, 23),
        )

    def test_binnen_het_deeg_niets_buiten(self) -> None:
        self._voorbeeld()
        self._dag(VRIJDAG)
        self._maak(VRIJDAG, 2)
        self.assertEqual(self._api_rij(VRIJDAG)["buiten_deeg"], 0)

    def test_zonder_vast_deeg_niets_buiten(self) -> None:
        self._bestel(ZATERDAG, 3)
        self.assertEqual(self._api_rij(ZATERDAG)["buiten_deeg"], 0)
