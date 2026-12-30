"""Koppelen, handmatig en bevestigen via de inkoopsleutel: grens 1-4 over HTTP (ADR-0019 Regel 8).

Het Havenga-scenario van 18 nov 2026 met neutrale namen: tien zakken van 25 kg die als
62.500 kg per regel in de massabalans belandden.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient

from api.models import AgentLogboek, AgentScope
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import BonControleStatus, Levering, Leveringsregel, LeveringStatus, Supplier

BASIS = "/api/v1/agent/inkoop/"


@override_settings(AGENT_API_ENABLED=True)
class AgentInkoopBevestigenApiTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.tenant.refresh_from_db()
        self.geheim = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Inkoop Mac",
            scopes=[AgentScope.INKOOP_LEZEN.value, AgentScope.INKOOP_SCHRIJVEN.value],
            dagen=30,
        ).geheim
        self.molen = Supplier.objects.create(tenant=self.tenant, name="Testmolen")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Testbloem")
        self.levering = Levering.objects.create(
            tenant=self.tenant, supplier=self.molen, controle_status=BonControleStatus.ROND
        )

    def _regel(self, netto_g: str | None = "250000", **velden: Any) -> Leveringsregel:
        basis: dict[str, Any] = {
            "levering": self.levering,
            "ruwe_naam": "Bloem 25 kg",
            "ingredient": self.bloem,
            "hoeveelheid": Decimal("10"),
            "eenheid": "zak",
            "netto_gewicht_g": Decimal(netto_g) if netto_g else None,
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def _post(self, pad: str, data: dict[str, Any]) -> Any:
        return APIClient().post(
            BASIS + pad, data, format="json", HTTP_AUTHORIZATION=f"Agent {self.geheim}"
        )

    def _bevestig(self, verwacht: dict[int, str]) -> Any:
        lijst = [{"regel_id": rid, "netto_g": g} for rid, g in verwacht.items()]
        return self._post(f"leveringen/{self.levering.pk}/bevestigen/", {"verwacht": lijst})

    def _status(self) -> str:
        self.levering.refresh_from_db()
        return str(self.levering.status)

    def test_koppelen_rekent_netto_en_laat_bio_staan(self) -> None:
        regel = self._regel(netto_g=None, ingredient=None, is_organic=True)

        resp = self._post(
            f"leveringen/{self.levering.pk}/regels/{regel.pk}/koppelen/",
            {"ingredient_id": self.bloem.pk, "inhoud_per_stuk": "25", "inhoud_eenheid": "kg"},
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.json()["netto_gewicht_g"]), Decimal("250000"))
        regel.refresh_from_db()
        self.assertEqual((regel.ingredient_id, regel.is_organic), (self.bloem.pk, True))

    def test_handmatig_wordt_concept_bij_bestaande_leverancier(self) -> None:
        resp = self._post(
            "handmatig/",
            {
                "leverancier": "TESTMOLEN",
                "leveringsdatum": "2026-11-20",
                "regels": [{"ingredient_id": self.bloem.pk, "hoeveelheid": "250", "eenheid": "kg"}],
            },
        )

        self.assertEqual(resp.status_code, 201, resp.content)
        levering = Levering.objects.get(pk=resp.json()["id"])
        self.assertEqual((levering.status, levering.supplier_id), ("concept", self.molen.pk))

    def test_koppelen_van_bevestigde_levering_is_409(self) -> None:
        regel = self._regel()
        Levering.objects.filter(pk=self.levering.pk).update(status=LeveringStatus.BEVESTIGD)

        resp = self._post(
            f"leveringen/{self.levering.pk}/regels/{regel.pk}/koppelen/",
            {"ingredient_id": self.bloem.pk, "inhoud_per_stuk": "50", "inhoud_eenheid": "kg"},
        )

        self.assertEqual(resp.status_code, 409)
        regel.refresh_from_db()
        self.assertEqual(regel.netto_gewicht_g, Decimal("250000"))

    def test_regel_van_andere_tenant_is_404(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-inkoop-koppel")
        vreemd = Levering.objects.create(tenant=ander)
        regel = Leveringsregel.objects.create(levering=vreemd, ruwe_naam="Meel")

        resp = self._post(
            f"leveringen/{vreemd.pk}/regels/{regel.pk}/koppelen/", {"ingredient_id": self.bloem.pk}
        )

        self.assertEqual(resp.status_code, 404)
        regel.refresh_from_db()
        self.assertIsNone(regel.ingredient_id)

    def test_onlogische_prijs_wacht_op_de_bakker_zonder_prijzen_te_tonen(self) -> None:
        Ingredient.objects.filter(pk=self.bloem.pk).update(
            cost_per_kg=Decimal("1.59"), created_at="2026-01-01T10:00:00Z"
        )
        regel = self._regel(inkoopprijs=Decimal("1000"), prijs_soort="per_kg")

        resp = self._bevestig({regel.pk: "250000"})

        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(self._status(), LeveringStatus.CONCEPT)
        tekst = resp.content.decode()
        self.assertIn(f"Regel {regel.pk}", tekst)
        self.assertNotIn("€", tekst)
        self.assertNotIn("1,59", tekst)
        self.bloem.refresh_from_db()
        self.assertEqual(self.bloem.cost_per_kg, Decimal("1.59"))

    def test_havenga_62500_kg_weigert_op_grens_2_en_4(self) -> None:
        regel = self._regel(netto_g="62500000")

        resp = self._bevestig({regel.pk: "250000"})

        self.assertEqual(resp.status_code, 409)
        redenen = " ".join(resp.json()["redenen"])
        self.assertIn("meer dan 400 kg", redenen)
        self.assertIn("meer dan 1% verschil", redenen)
        self.assertEqual(self._status(), LeveringStatus.CONCEPT)

    def test_verwacht_netto_half_procent_ernaast_mag(self) -> None:
        regel = self._regel()

        resp = self._bevestig({regel.pk: "251250"})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._status(), LeveringStatus.BEVESTIGD)
        log = AgentLogboek.objects.get(tool="levering_bevestigen")
        self.assertEqual(
            (log.uitkomst, log.voor, log.na),
            ("gelukt", {"status": "concept"}, {"status": "bevestigd"}),
        )

    def test_verwacht_netto_twee_procent_ernaast_weigert(self) -> None:
        regel = self._regel()

        resp = self._bevestig({regel.pk: "255000"})

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(self._status(), LeveringStatus.CONCEPT)
        self.assertEqual(AgentLogboek.objects.get(tool="levering_bevestigen").uitkomst, "geweigerd")

    def test_kloppend_verzonnen_netto_boven_400_kg_weigert_op_grens_2(self) -> None:
        regel = self._regel(netto_g="500000")

        resp = self._bevestig({regel.pk: "500000"})

        self.assertEqual(resp.status_code, 409)
        self.assertIn("meer dan 400 kg", " ".join(resp.json()["redenen"]))

    def test_niet_ronde_bon_is_409_met_reden(self) -> None:
        Levering.objects.filter(pk=self.levering.pk).update(
            controle_status=BonControleStatus.SOM_WIJKT_AF
        )
        regel = self._regel()

        resp = self._bevestig({regel.pk: "250000"})

        self.assertEqual(resp.status_code, 409)
        self.assertIn("rekent niet rond", " ".join(resp.json()["redenen"]))

    def test_toch_meesturen_kan_niet(self) -> None:
        regel = self._regel()

        resp = self._post(
            f"leveringen/{self.levering.pk}/bevestigen/",
            {"verwacht": [{"regel_id": regel.pk, "netto_g": "250000"}], "toch": True},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._status(), LeveringStatus.CONCEPT)

    def test_bevestigde_levering_is_daarna_niet_meer_te_wijzigen(self) -> None:
        regel = self._regel()
        self._bevestig({regel.pk: "250000"})

        koppel = self._post(
            f"leveringen/{self.levering.pk}/regels/{regel.pk}/koppelen/",
            {"ingredient_id": self.bloem.pk},
        )
        opnieuw = self._bevestig({regel.pk: "250000"})

        self.assertEqual((koppel.status_code, opnieuw.status_code), (409, 409))
        regel.refresh_from_db()
        self.assertEqual(regel.netto_gewicht_g, Decimal("250000"))

    def test_levering_van_andere_tenant_is_404(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-inkoop-bevestig")
        vreemd = Levering.objects.create(tenant=ander, controle_status=BonControleStatus.ROND)

        resp = self._post(f"leveringen/{vreemd.pk}/bevestigen/", {"verwacht": []})

        self.assertEqual(resp.status_code, 404)
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.status, LeveringStatus.CONCEPT)
