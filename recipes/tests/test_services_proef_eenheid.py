"""g of kg in een proef geldt alleen voor die proef (eindproef 9 dec 2026, de productowner "1a").

Een klik op g/kg in een proef veranderde de keuze van het recept zelf: v1 in de leesstand en elke
andere proef stonden daarna ook op kg (zout 0,3 g werd 0,000 kg). Nu bewaart een proef zijn eigen
keuze; die gaat pas naar het recept als de proef in gebruik wordt genomen.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client

from core.models import TenantStaff
from recipes.models import Recipe
from recipes.models_versie import RecipeVersionStatus
from recipes.services.recept_eenheid import (
    beginkeuze,
    eenheden_van,
    eenheden_van_proef,
    neem_eenheden_over,
    zet_proef_eenheden,
)
from recipes.services.recept_in_gebruik import neem_in_gebruik
from recipes.services.recept_proef import maak_proef
from recipes.tests.test_services_recept_versie import VersieBasis


class ProefEenheidTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.user = User.objects.create_user(username="proefeenheid", password="geheim-123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="proefeenheid", password="geheim-123")
        self.waterkey = str(self.waterregel.pk)
        self.proef = maak_proef(self.brood, "eind9-eenheid")
        self.andere = maak_proef(self.brood, "eind9-pdc")

    def _post(self, body: dict[str, Any]) -> Any:
        return self.client.post(
            f"/recipes/api/recipes/{self.brood.pk}/eenheden/",
            data=json.dumps(body),
            content_type="application/json",
        )

    def _detail(self, versie: Any = None) -> dict[str, Any]:
        query = f"?versie={versie.pk}" if versie is not None else ""
        antwoord = self.client.get(f"/recipes/api/recipes/{self.brood.pk}/{query}")
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        return dict(antwoord.json()["eenheden"])

    def test_klik_in_een_proef_raakt_alleen_die_proef(self) -> None:
        antwoord = self._post(
            {"versie": self.proef.pk, "standaard": "", "regels": {self.waterkey: "kg"}}
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.assertEqual(
            self._detail(self.proef), {"standaard": "", "regels": {self.waterkey: "kg"}}
        )
        self.brood.refresh_from_db()
        self.assertEqual(eenheden_van(self.brood), {"standaard": "", "regels": {}})
        self.assertEqual(self._detail(), {"standaard": "", "regels": {}})
        self.assertEqual(self._detail(self.andere), {"standaard": "", "regels": {}})

    def test_een_nieuwe_proef_neemt_de_keuze_van_het_recept_over(self) -> None:
        self.brood.eenheden = {"standaard": "kg", "regels": {self.waterkey: "g"}}
        self.brood.save(update_fields=["eenheden"])
        nieuw = maak_proef(self.brood, "derde")
        self.assertEqual(self._detail(nieuw), {"standaard": "kg", "regels": {self.waterkey: "g"}})

    def test_in_gebruik_nemen_neemt_de_keuze_mee(self) -> None:
        self._post({"versie": self.proef.pk, "standaard": "kg", "regels": {self.waterkey: "g"}})
        neem_in_gebruik(self.proef)
        self.brood.refresh_from_db()
        regels = {
            str(r.pk): r.ingredient.name
            for r in self.brood.recipe_ingredients.select_related("ingredient")
        }
        keuze = eenheden_van(self.brood)
        self.assertEqual(keuze["standaard"], "kg")
        self.assertEqual({regels[k]: v for k, v in keuze["regels"].items()}, {"V-water": "g"})

    def test_weigert_een_vreemde_of_geen_proef(self) -> None:
        self.proef.status = RecipeVersionStatus.WEGGEGOOID
        self.proef.save(update_fields=["status"])
        anders = Recipe.objects.create(tenant=self.tenant, name="Ander")
        vreemd = maak_proef(anders, "vreemd")
        for versie in (self.proef.pk, vreemd.pk, 999999):
            with self.subTest(versie=versie):
                antwoord = self._post({"versie": versie, "standaard": "kg", "regels": {}})
                self.assertIn(antwoord.status_code, (400, 404))
        self.brood.refresh_from_db()
        self.assertEqual(eenheden_van(self.brood), {"standaard": "", "regels": {}})

    def test_regel_alleen_in_de_proef_houdt_zijn_keuze_na_in_gebruik_nemen(self) -> None:
        from recipes.models import Ingredient

        zout = Ingredient.objects.create(tenant=self.tenant, name="V-zout")
        snapshot = dict(self.proef.snapshot)
        snapshot["regels"] = [
            *snapshot["regels"],
            {
                "ingredient_id": zout.pk,
                "naam": "V-zout",
                "percentage": "2",
                "amount_grams": "76",
                "input_mode": "pct",
                "is_flour": False,
                "is_weekwater": False,
                "display_order": 9,
            },
        ]
        self.proef.snapshot = snapshot
        self.proef.save(update_fields=["snapshot"])
        regels = {
            r["name"]: str(r["regel_id"])
            for r in self.client.get(
                f"/recipes/api/recipes/{self.brood.pk}/?versie={self.proef.pk}"
            ).json()["ingredients"]
        }
        self.assertTrue(regels["V-zout"].startswith("-"), regels)
        antwoord = self._post(
            {"versie": self.proef.pk, "standaard": "", "regels": {regels["V-zout"]: "kg"}}
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        neem_in_gebruik(self.proef)
        rij = self.brood.recipe_ingredients.get(ingredient=zout)
        self.brood.refresh_from_db()
        self.assertEqual(eenheden_van(self.brood)["regels"], {str(rij.pk): "kg"})

    def test_services_rechtstreeks(self) -> None:
        """De vier diensten zonder de view: zetten, lezen, beginkeuze en overnemen met vertaling."""
        self.assertEqual(beginkeuze(self.brood), {"standaard": "", "regels": {}})
        zet_proef_eenheden(self.proef, standaard="kg", regels={self.waterkey: "g"})
        self.proef.refresh_from_db()
        self.assertEqual(
            eenheden_van_proef(self.proef), {"standaard": "kg", "regels": {self.waterkey: "g"}}
        )
        self.assertEqual(beginkeuze(self.brood, self.proef), eenheden_van_proef(self.proef))
        with self.assertRaises(ValueError):
            zet_proef_eenheden(self.proef, standaard="kg", regels={"999999": "g"})
        neem_eenheden_over(self.proef, {self.waterkey: self.waterkey})
        self.brood.refresh_from_db()
        self.assertEqual(
            eenheden_van(self.brood), {"standaard": "kg", "regels": {self.waterkey: "g"}}
        )
