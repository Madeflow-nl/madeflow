"""Invoereenheid g/kg van een recept (productowner 6 dec 2026, "1c" en "2a"): service, serializer, endpoint."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client

from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.recept_eenheid import eenheden_van, regelsleutel, zet_eenheden
from recipes.services.recept_versie import bouw_snapshot


def _regel(recept: Recipe, naam: str, volgorde: int = 0) -> RecipeIngredient:
    ingredient, _ = Ingredient.objects.get_or_create(tenant=recept.tenant, name=naam)
    return RecipeIngredient.objects.create(
        recipe=recept, ingredient=ingredient, amount_grams=100, display_order=volgorde
    )


class ReceptEenheidServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(tenant=self.tenant, name="Brood")
        self.zout = _regel(self.recept, "Zeezout")
        self.bloem = _regel(self.recept, "Bloem", 1)

    def test_regelsleutel_is_het_regel_id(self) -> None:
        self.assertEqual(regelsleutel(12), "12")
        self.assertEqual(regelsleutel(" 12 "), "12")
        for fout in ("", "zout", "0", "-3", "1" * 13, "nieuw-1"):
            self.assertEqual(regelsleutel(fout), "", fout)

    def test_zonder_keuze_automatisch(self) -> None:
        self.assertEqual(eenheden_van(self.recept), {"standaard": "", "regels": {}})

    def test_standaard_en_regels_een_regel_gelijk_aan_de_standaard_valt_weg(self) -> None:
        zout, bloem = str(self.zout.pk), str(self.bloem.pk)
        uit = zet_eenheden(self.recept, standaard="kg", regels={zout: "g", bloem: "kg"})
        self.assertEqual(uit, {"standaard": "kg", "regels": {zout: "g"}})
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.eenheden, {"standaard": "kg", "regels": {zout: "g"}})
        self.assertTrue(
            ActivityLog.objects.filter(action="recept_eenheden", target_id=self.recept.pk).exists()
        )

    def test_k19_twee_regels_met_hetzelfde_ingredient_kunnen_verschillen(self) -> None:
        water1, water2 = _regel(self.recept, "Water", 2), _regel(self.recept, "Water", 3)
        uit = zet_eenheden(
            self.recept, standaard="", regels={str(water1.pk): "g", str(water2.pk): "kg"}
        )
        self.assertEqual(uit["regels"], {str(water1.pk): "g", str(water2.pk): "kg"})

    def test_onbekende_eenheid_of_sleutel_weigert(self) -> None:
        with self.assertRaises(ValueError):
            zet_eenheden(self.recept, standaard="ml", regels={})
        with self.assertRaises(ValueError):
            zet_eenheden(self.recept, standaard="g", regels={"  ": "kg"})
        with self.assertRaises(ValueError):
            zet_eenheden(self.recept, standaard="g", regels={"zeezout": "kg"})

    def test_een_regel_van_een_ander_recept_of_andere_bakkerij_weigert(self) -> None:
        ander = Recipe.objects.create(tenant=self.tenant, name="Ander")
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")
        for regel in (_regel(ander, "Gist"), _regel(vreemd, "Gist")):
            with self.assertRaises(ValueError):
                zet_eenheden(self.recept, standaard="g", regels={str(regel.pk): "kg"})
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.eenheden, {})

    def test_zelfde_keuze_schrijft_en_logt_niet_opnieuw(self) -> None:
        zet_eenheden(self.recept, standaard="g", regels={})
        zet_eenheden(self.recept, standaard="g", regels={})
        self.assertEqual(ActivityLog.objects.filter(action="recept_eenheden").count(), 1)

    def test_rommel_in_de_database_wordt_opgeschoond(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(
            eenheden={"standaard": "ml", "regels": {"": "kg", "Gist": "lb", "7": "lb", "8": "g"}}
        )
        self.recept.refresh_from_db()
        self.assertEqual(eenheden_van(self.recept), {"standaard": "", "regels": {"8": "g"}})

    def test_buiten_de_receptversies(self) -> None:
        """g of kg kiezen is geen receptwijziging: de snapshot blijft gelijk."""
        voor = bouw_snapshot(self.recept)
        zet_eenheden(self.recept, standaard="kg", regels={str(self.zout.pk): "g"})
        self.assertEqual(bouw_snapshot(self.recept), voor)

    def test_daarna_opslaan_geeft_geen_conflict(self) -> None:
        """Koude blik ecee1cee7 M4: g/kg wisselen en daarna opslaan met het tijdstip van laden."""
        from recipes.services.recipe_structure_update import update_recipe_structure

        geladen = self.recept.updated_at
        zet_eenheden(self.recept, standaard="kg", regels={})
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.updated_at, geladen)
        update_recipe_structure(
            recipe=self.recept,
            tenant=self.tenant,
            name="Brood",
            loaded_updated_at=geladen,
        )
        self.assertEqual(eenheden_van(self.recept)["standaard"], "kg")


class ReceptEenheidEndpointTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(tenant=self.tenant, name="Brood")
        self.user = User.objects.create_user(username="eenheid", password="geheim-123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="eenheid", password="geheim-123")

    def _post(self, recept_id: int, body: object) -> Any:
        return self.client.post(
            f"/recipes/api/recipes/{recept_id}/eenheden/",
            data=json.dumps(body),
            content_type="application/json",
        )

    def test_zet_en_detail_geeft_het_terug(self) -> None:
        zout = str(_regel(self.recept, "Zout").pk)
        antwoord = self._post(self.recept.pk, {"standaard": "kg", "regels": {zout: "g"}})
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(antwoord.json()["eenheden"], {"standaard": "kg", "regels": {zout: "g"}})
        detail = self.client.get(f"/recipes/api/recipes/{self.recept.pk}/").json()
        self.assertEqual(detail["eenheden"], {"standaard": "kg", "regels": {zout: "g"}})

    def test_ongeldig_en_andere_bakkerij(self) -> None:
        self.assertEqual(self._post(self.recept.pk, {"standaard": "liter"}).status_code, 400)
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")
        regel = str(_regel(vreemd, "Gist").pk)
        self.assertEqual(
            self._post(self.recept.pk, {"standaard": "g", "regels": {regel: "kg"}}).status_code,
            400,
        )
        ander = Recipe.objects.create(tenant=self.other_tenant, name="Van een ander")
        self.assertEqual(self._post(ander.pk, {"standaard": "g"}).status_code, 404)


class SubreceptRegelTests(ReceptEenheidEndpointTests):
    """Koude blik 9 dec 2026: een regel van een subrecept hoort bij het subrecept. De ouder weigert
    hem (``test_een_regel_van_een_ander_recept_of_andere_bakkerij_weigert``); het scherm stuurt
    hem naar /eenheden/ van het subrecept en leest hem terug uit ``components[].eenheden``."""

    def test_regel_van_het_subrecept_bij_het_subrecept(self) -> None:
        from recipes.models import RecipeComposition

        kind = Recipe.objects.create(tenant=self.tenant, name="Poolish")
        RecipeComposition.objects.create(
            parent_recipe=self.recept, child_recipe=kind, role="voorbereiding", amount_grams=200
        )
        gist = str(_regel(kind, "Gist").pk)
        ouder = self._post(self.recept.pk, {"standaard": "kg", "regels": {gist: "g"}})
        self.assertEqual(ouder.status_code, 400)
        eigen = self._post(kind.pk, {"standaard": "", "regels": {gist: "kg"}})
        self.assertEqual(eigen.status_code, 200)
        detail = self.client.get(f"/recipes/api/recipes/{self.recept.pk}/").json()
        self.assertEqual(detail["eenheden"], {"standaard": "", "regels": {}})
        self.assertEqual(
            [c["eenheden"] for c in detail["components"]],
            [{"standaard": "", "regels": {gist: "kg"}}],
        )


class EenhedenOpRegelIdMigratieTests(TwoTenantTestCase):
    """0052: de keuze van ingrediëntnaam naar regel-id en terug (R9b1)."""

    def test_naam_wordt_regel_id_dubbel_krijgt_beide_onbekend_valt_weg(self) -> None:
        import importlib

        from django.apps import apps

        migratie: Any = importlib.import_module("recipes.migrations.0052_eenheden_op_regel_id")
        recept = Recipe.objects.create(tenant=self.tenant, name="Brood")
        water1, water2 = _regel(recept, "Water"), _regel(recept, "Water", 1)
        zout = _regel(recept, "Zee Zout", 2)
        _regel(recept, "Bloem", 3)
        leeg = Recipe.objects.create(tenant=self.tenant, name="Zonder keuze")
        Recipe.objects.filter(pk=recept.pk).update(
            eenheden={"standaard": "kg", "regels": {"water": "g", "zee  zout": "g", "gist": "g"}}
        )

        migratie.naar_regel_id(apps, None)
        recept.refresh_from_db()
        self.assertEqual(
            recept.eenheden,
            {
                "standaard": "kg",
                "regels": {str(water1.pk): "g", str(water2.pk): "g", str(zout.pk): "g"},
            },
        )
        self.assertEqual(eenheden_van(recept)["regels"], recept.eenheden["regels"])
        leeg.refresh_from_db()
        self.assertEqual(leeg.eenheden, {})

        migratie.naar_naam(apps, None)
        recept.refresh_from_db()
        self.assertEqual(
            recept.eenheden, {"standaard": "kg", "regels": {"water": "g", "zee zout": "g"}}
        )
