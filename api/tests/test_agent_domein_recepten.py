"""Domein recepten via de brede agent-sleutel (ADR-0019, COMMIT_8)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.agent_domeinen import recepten
from api.models import AgentLogboek, AgentOntgrendeling, AgentScope
from api.services import agent_terugzetten
from api.services.agent_actie import ActieFout
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, PreparationStep, Recipe, RecipeIngredient

LEES = "/api/v1/agent/beheer/lees/"
ACTIE = "/api/v1/agent/beheer/actie/"


@override_settings(AGENT_API_ENABLED=True)
class AgentReceptenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        uitgifte = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BEHEER.value],
            dagen=30,
        )
        AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=uitgifte.token,
            van=timezone.now() - timedelta(minutes=1),
            tot=timezone.now() + timedelta(hours=1),
        )
        self.api = APIClient(HTTP_AUTHORIZATION=f"Agent {uitgifte.geheim}")
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Rozijnenbrood",
            default_quantity=10,
            bake_loss=Decimal("10.0"),
        )
        bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Tarwebloem Lennox", allergens=["gluten"]
        )
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=bloem, amount_grams=Decimal("1000"), is_flour=True
        )
        PreparationStep.objects.create(recipe=self.recept, instruction="Kneden", display_order=0)

    def _lees(self, tool: str, params: dict[str, Any]) -> Any:
        return self.api.post(LEES, {"tool": tool, "params": params}, format="json")

    def _actie(self, tool: str, params: dict[str, Any]) -> Any:
        return self.api.post(ACTIE, {"tool": tool, "params": params}, format="json")

    def test_zoeken_en_lezen(self) -> None:
        resp = self._lees("recepten_zoeken", {"tekst": "rozijn"})
        self.assertEqual(resp.json()["recepten"][0]["id"], self.recept.pk)
        data = self._lees("recept_lezen", {"recept_id": self.recept.pk}).json()
        self.assertEqual(data["ingredienten"][0]["naam"], "Tarwebloem Lennox")
        self.assertEqual(data["stappen"][0]["instructie"], "Kneden")
        self.assertEqual(data["productie"]["bake_loss"], "10.0")

    def test_productie_wijzigen_logt_bakkerstaal_en_is_terug_te_zetten(self) -> None:
        resp = self._actie(
            "recept_productie_wijzigen", {"recept_id": self.recept.pk, "bake_loss": "12.5"}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.bake_loss, Decimal("12.5"))
        regel = AgentLogboek.objects.get(tenant=self.tenant, tool="recept_productie_wijzigen")
        self.assertEqual(regel.voor, {"bake_loss": "10.0"})
        self.assertIn("bakverlies (%) 10.0 wordt 12.5", (regel.na or {})["_zin"])
        uit = agent_terugzetten.zet_terug(self.tenant, regel.volgnummer, self.user)
        self.assertTrue(uit.gelukt, uit.melding)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.bake_loss, Decimal("10.0"))

    def test_stappen_vervangen_en_terugzetten(self) -> None:
        resp = self._actie(
            "recept_stappen_wijzigen",
            {
                "recept_id": self.recept.pk,
                "stappen": [
                    {"instructie": "Kneden 8 min"},
                    {"instructie": "Bakken", "temperatuur": 230},
                ],
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.recept.preparation_steps.count(), 2)
        regel = AgentLogboek.objects.get(tenant=self.tenant, tool="recept_stappen_wijzigen")
        agent_terugzetten.zet_terug(self.tenant, regel.volgnummer, self.user)
        self.assertEqual(
            list(self.recept.preparation_steps.values_list("instruction", flat=True)), ["Kneden"]
        )

    def test_recept_van_andere_tenant_niet_gevonden(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-recept")
        vreemd = Recipe.objects.create(tenant=ander, name="Geheim brood")
        resp = self._actie("recept_productie_wijzigen", {"recept_id": vreemd.pk, "bake_loss": "1"})
        self.assertEqual(resp.status_code, 404)
        resp = self._lees("recept_lezen", {"recept_id": vreemd.pk})
        self.assertEqual(resp.status_code, 404)

    def test_ongeldige_invoer(self) -> None:
        for params in (
            {"recept_id": self.recept.pk},
            {"recept_id": self.recept.pk, "bake_loss": "150"},
            {"recept_id": self.recept.pk, "default_quantity": 0},
        ):
            with self.subTest(params=params):
                self.assertEqual(self._actie("recept_productie_wijzigen", params).status_code, 400)

    def test_terug_zonder_eigen_waarde_kan_niet(self) -> None:
        with self.assertRaises(ActieFout):
            recepten.terug_productie({"batch_g": None}, str(self.recept.pk))

    def test_productie_via_dezelfde_opslag_als_het_scherm(self) -> None:
        """R13c: de agent gaat door ``sla_recept_op``; verlies met null = volgt de standaard."""
        resp = self._actie(
            "recept_productie_wijzigen",
            {"recept_id": self.recept.pk, "default_quantity": 12, "bake_loss": None},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.default_quantity, 12)
        self.assertIsNone(self.recept.bake_loss)

    def test_terug_naar_volgt_de_standaard(self) -> None:
        """R13c: een verlies dat de standaard volgde, gaat terug naar "volgt de standaard"."""
        self.assertEqual(
            recepten.terug_productie({"production_loss": None}, str(self.recept.pk)),
            {"recept_id": self.recept.pk, "production_loss": None},
        )

    # --- R16d: het batchgewicht (batch_g) in plaats van het stuksgewicht ---

    def _gram(self) -> Decimal | None:
        return self.recept.recipe_ingredients.get().amount_grams

    def test_batch_g_schaalt_naar_rato_en_is_terug_te_zetten(self) -> None:
        resp = self._actie(
            "recept_productie_wijzigen", {"recept_id": self.recept.pk, "batch_g": "2500"}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.batch_g, Decimal("2500.00"))
        self.assertEqual(self._gram(), Decimal("2500.00"))  # G5: de regel schaalt mee
        self.assertEqual(self.recept.default_quantity, 10)  # het aantal blijft
        regel = AgentLogboek.objects.get(tenant=self.tenant, tool="recept_productie_wijzigen")
        self.assertIn("batchgewicht (g)", (regel.na or {})["_zin"])
        uit = agent_terugzetten.zet_terug(self.tenant, regel.volgnummer, self.user)
        self.assertTrue(uit.gelukt, uit.melding)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.batch_g, Decimal("1000.00"))
        self.assertEqual(self._gram(), Decimal("1000.00"))

    def test_batch_g_met_aantal_houdt_de_gevraagde_batch(self) -> None:
        resp = self._actie(
            "recept_productie_wijzigen",
            {"recept_id": self.recept.pk, "batch_g": "1500", "default_quantity": 20},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recept.refresh_from_db()
        self.assertEqual(
            (self.recept.default_quantity, self.recept.batch_g), (20, Decimal("1500.00"))
        )

    def test_batch_g_per_batch_het_stuk_volgt(self) -> None:
        """V-batch: de batch ligt vast, het stuk volgt uit batch / aantal (zonder verlies)."""
        Recipe.objects.filter(pk=self.recept.pk).update(
            batch_invoer=True, bake_loss=0, production_loss=0
        )
        resp = self._actie(
            "recept_productie_wijzigen", {"recept_id": self.recept.pk, "batch_g": "2000"}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.batch_g, Decimal("2000.00"))
        self.assertEqual(self.recept.final_weight, Decimal("200.00"))

    def test_ongeldig_batchgewicht_bewaart_niets(self) -> None:
        for waarde in ("0", "-5", "0.5", "1000001", "veel"):
            with self.subTest(waarde=waarde):
                resp = self._actie(
                    "recept_productie_wijzigen", {"recept_id": self.recept.pk, "batch_g": waarde}
                )
                self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._gram(), Decimal("1000"))
        self.assertFalse(AgentLogboek.objects.filter(tool="recept_productie_wijzigen").exists())

    def test_stuksgewicht_geeft_een_melding_en_schrijft_niets(self) -> None:
        for veld in ("final_weight", "batch_gewicht"):
            with self.subTest(veld=veld):
                resp = self._actie(
                    "recept_productie_wijzigen",
                    {"recept_id": self.recept.pk, veld: "500", "default_quantity": 12},
                )
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn("batch_g", resp.content.decode())
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.default_quantity, 10)
        self.assertFalse(AgentLogboek.objects.filter(tool="recept_productie_wijzigen").exists())

    def test_oude_logboekregel_kan_niet_terug(self) -> None:
        """Stuksgewicht of het batchgewicht van vóór 5 dec: nooit als batch gelezen."""
        for voor in (
            {"final_weight": "250.00"},
            {"batch_gewicht": "46000.00"},
            {"batch_gewicht": None, "default_quantity": 10},
        ):
            with self.subTest(voor=voor):
                with self.assertRaisesMessage(ActieFout, "kan niet worden teruggezet"):
                    recepten.terug_productie(voor, str(self.recept.pk))

    def test_batch_g_na_klanttekst_wordt_een_voorstel(self) -> None:
        AgentOntgrendeling.objects.filter(tenant=self.tenant).update(
            klanttekst_gelezen_op=timezone.now()
        )
        resp = self._actie(
            "recept_productie_wijzigen", {"recept_id": self.recept.pk, "batch_g": "2500"}
        )
        self.assertEqual(resp.status_code, 202, resp.content)
        self.assertIn("voorstel_id", resp.json())
        self.assertEqual(self._gram(), Decimal("1000"))

    def test_lezen_geeft_batch_en_productgewicht_geen_stuksgewicht(self) -> None:
        from products.models import Product

        Product.objects.create(
            tenant=self.tenant, name="Rozijnenbol", recipe=self.recept, weight_grams=90
        )
        Product.objects.create(
            tenant=self.tenant, name="Weg", recipe=self.recept, weight_grams=1, is_active=False
        )
        Recipe.objects.filter(pk=self.recept.pk).update(batch_g=Decimal("1000"))
        data = self._lees("recept_lezen", {"recept_id": self.recept.pk}).json()
        self.assertEqual(data["productie"]["batch_g"], "1000.00")
        # Fijn bewaard (0,0001 g, de productowner 9 dec "1a"): naar buiten op 0,01 g, zoals de regels.
        Recipe.objects.filter(pk=self.recept.pk).update(batch_g=Decimal("682.1834"))
        data = self._lees("recept_lezen", {"recept_id": self.recept.pk}).json()
        self.assertEqual(data["productie"]["batch_g"], "682.18")
        self.assertNotIn("final_weight", data["productie"])
        self.assertEqual(
            [(p["naam"], p["gewicht_g"]) for p in data["producten"]], [("Rozijnenbol", 90)]
        )
