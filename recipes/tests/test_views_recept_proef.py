"""Tests voor de proef-API (ADR-0023, COMMIT_B4)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, cast

from django.http import HttpRequest
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from core.middleware import DemoReadOnlyMiddleware
from recipes.models import Ingredient, Recipe
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_versie import bouw_snapshot
from recipes.tests.test_services_recept_versie import VersieBasis


class ProefApiTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])

    def _post(self, naam: str, args: list[int], body: dict[str, Any]) -> Any:
        return self.client.post(
            reverse(f"recipes:{naam}", args=args), json.dumps(body), content_type="application/json"
        )

    def _structuur(self, water: str) -> dict[str, Any]:
        return {
            "name": "V-brood",
            "input_mode": "gram",
            "ingredients": [
                {
                    "ingredient_name": "V-bloem",
                    "percentage": "100",
                    "amount_grams": "3800",
                    "is_flour": True,
                },
                {
                    "ingredient_name": "V-water",
                    "percentage": water,
                    "amount_grams": "2660",
                    "display_order": 1,
                },
            ],
            "components": [
                {
                    "child_recipe_id": self.desem.pk,
                    "role": "voorbereiding",
                    "amount_grams": "939",
                    "percentage": "24.71",
                }
            ],
            "preparation_steps": [{"instruction": "Kneden", "duration_minutes": 10}],
        }

    def test_maken_opslaan_lijst_en_weggooien(self) -> None:
        live = bouw_snapshot(self.brood)
        r = self._post("api_proef_maken", [self.brood.pk], {"naam": "meer water"})
        self.assertEqual(r.status_code, 200)
        proef = r.json()

        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            {
                "structuur": self._structuur("72"),
                "productie": {"batch_g": "6600"},
                "geladen_bijgewerkt": proef["bijgewerkt"],
            },
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("V-water", [w["naam"] for w in r.json()["wijzigingen"]])
        self.assertEqual(bouw_snapshot(self.brood), live)  # live recept onaangeroerd

        lijst = self.client.get(reverse("recipes:api_recept_versies", args=[self.brood.pk])).json()[
            "versies"
        ]
        self.assertEqual(
            [(v["nummer"], v["status"]) for v in lijst], [(2, "proef"), (1, "in_gebruik")]
        )
        detail = self.client.get(
            reverse("recipes:api_recept_versie", args=[self.brood.pk, proef["id"]])
        ).json()
        # R16e: de getypte batch staat in de proef; het stuk volgt eruit.
        self.assertEqual(Decimal(detail["snapshot"]["recept"]["batch_g"]), Decimal("6600"))

        r = self._post("api_proef_weggooien", [self.brood.pk, proef["id"]], {})
        self.assertEqual(r.json()["status"], RecipeVersionStatus.WEGGEGOOID)

    def test_verouderde_stand_geeft_409(self) -> None:
        proef = self._post("api_proef_maken", [self.brood.pk], {"naam": "a"}).json()
        body = {"structuur": self._structuur("72"), "geladen_bijgewerkt": proef["bijgewerkt"]}
        self.assertEqual(
            self._post("api_proef_opslaan", [self.brood.pk, proef["id"]], body).status_code, 200
        )
        r = self._post("api_proef_opslaan", [self.brood.pk, proef["id"]], body)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "stale_write"))

    def test_schakelaar_uit_of_andere_bakkerij_geeft_404(self) -> None:
        vreemd = Recipe.objects.create(
            tenant=self.other_tenant, name="V-vreemd", final_weight=Decimal("500")
        )
        self.assertEqual(self._post("api_proef_maken", [vreemd.pk], {"naam": "x"}).status_code, 404)
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(
            self._post("api_proef_maken", [self.brood.pk], {"naam": "x"}).status_code, 404
        )
        self.assertEqual(
            self.client.get(
                reverse("recipes:api_recept_versies", args=[self.brood.pk])
            ).status_code,
            404,
        )

    def test_nieuw_subrecept_in_een_proef_geeft_400(self) -> None:
        proef = self._post("api_proef_maken", [self.brood.pk], {"naam": "a"}).json()
        structuur = self._structuur("72")
        structuur["components"] = [
            {"new_recipe": {"name": "Nieuw", "ingredients": []}, "role": "voorbereiding"}
        ]
        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            {"structuur": structuur, "geladen_bijgewerkt": proef["bijgewerkt"]},
        )
        self.assertEqual(r.status_code, 400)

    def test_gevolgen_en_in_gebruik_nemen(self) -> None:
        proef = self._post("api_proef_maken", [self.brood.pk], {"naam": "meer water"}).json()
        body = {"structuur": self._structuur("72"), "geladen_bijgewerkt": proef["bijgewerkt"]}
        self._post("api_proef_opslaan", [self.brood.pk, proef["id"]], body)

        gevolgen = self.client.get(
            reverse("recipes:api_proef_gevolgen", args=[self.brood.pk, proef["id"]])
        ).json()
        self.assertEqual(gevolgen["allergenen_erbij"], [])

        gezien = {"geladen_bijgewerkt": gevolgen["bijgewerkt"]}
        verleden = self._post(
            "api_proef_in_gebruik",
            [self.brood.pk, proef["id"]],
            gezien | {"ingangsdatum": "2020-01-01"},
        )
        self.assertEqual(verleden.status_code, 400)
        oud = self._post(
            "api_proef_in_gebruik",
            [self.brood.pk, proef["id"]],
            {"geladen_bijgewerkt": proef["bijgewerkt"]},
        )
        self.assertEqual(oud.status_code, 409)
        r = self._post("api_proef_in_gebruik", [self.brood.pk, proef["id"]], gezien)
        self.assertEqual(r.json()["status"], RecipeVersionStatus.IN_GEBRUIK)
        water = self.brood.recipe_ingredients.get(ingredient=self.water)  # regels worden hermaakt
        self.assertEqual(water.percentage, Decimal("72"))

    def test_gedeeld_subrecept_zonder_keuze_geeft_400_met_de_gebruikers(self) -> None:
        from recipes.models import RecipeComposition, RecipeIngredient

        RecipeIngredient.objects.create(
            recipe=self.desem, ingredient=self.bloem, amount_grams=Decimal("500"), is_flour=True
        )
        tweede = Recipe.objects.create(
            tenant=self.tenant, name="V-tweede", final_weight=Decimal("400")
        )
        RecipeComposition.objects.create(
            parent_recipe=tweede,
            child_recipe=self.desem,
            role="voorbereiding",
            amount_grams=Decimal("300"),
        )
        proef = self._post("api_proef_maken", [self.brood.pk], {"naam": "desem"}).json()
        structuur = self._structuur("70") | {
            "modified_child_recipes": [
                {
                    "recipe_id": self.desem.pk,
                    "ingredients": [
                        {"ingredient_name": "V-bloem", "amount_grams": "520", "is_flour": True}
                    ],
                }
            ]
        }
        body = {"structuur": structuur, "geladen_bijgewerkt": proef["bijgewerkt"]}

        r = self._post("api_proef_opslaan", [self.brood.pk, proef["id"]], body)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "subrecept_keuze"))
        self.assertEqual(r.json()["subrecepten"][0]["gebruikers"], ["V-tweede"])

        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            body | {"subrecept_keuzes": {str(self.desem.pk): "eigen"}},
        )
        self.assertEqual(r.status_code, 200, r.content)
        detail = self.client.get(
            reverse("recipes:api_recept_versie", args=[self.brood.pk, proef["id"]])
        ).json()
        self.assertEqual(detail["kindproeven"][0]["keuze"], "eigen")


class ProefNieuwIngredientEnNotitiesTests(VersieBasis):
    """Receptscherm duidelijker (Ruben, Zaaikamer, 3 dec 2026): een proef maakt nieuw getypte
    ingrediënten echt aan en geen opslag maakt de notities leeg als het scherm ze niet meestuurt."""

    def _post(self, naam: str, args: list[int], body: dict[str, Any]) -> Any:
        return ProefApiTests._post(cast(Any, self), naam, args, body)

    def _structuur(self, water: str) -> dict[str, Any]:
        return ProefApiTests._structuur(cast(Any, self), water)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        Recipe.objects.filter(pk=self.brood.pk).update(notes="Bron: Excel van de bakker")
        self.brood.refresh_from_db()

    def _sla_proef_op(self, structuur: dict[str, Any]) -> RecipeVersion:
        proef = self._post("api_proef_maken", [self.brood.pk], {"naam": "toer"}).json()
        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            {
                "structuur": structuur,
                "productie": {"batch_g": "6600"},
                "geladen_bijgewerkt": proef["bijgewerkt"],
            },
        )
        self.assertEqual(r.status_code, 200, r.content)
        return RecipeVersion.objects.get(pk=proef["id"])

    def test_nieuw_ingredient_in_een_proef_bestaat_echt(self) -> None:
        structuur = self._structuur("70")
        structuur["ingredients"].append(
            {"ingredient_name": "Toerboter", "percentage": "50", "display_order": 2}
        )
        proef = self._sla_proef_op(structuur)

        toer = Ingredient.objects.get(tenant=self.tenant, name="Toerboter")
        regel = next(r for r in proef.snapshot["regels"] if r["naam"] == "Toerboter")
        self.assertEqual(regel["ingredient_id"], toer.pk)

    def test_proef_laat_de_notities_staan(self) -> None:
        proef = self._sla_proef_op(self._structuur("70"))
        self.assertEqual(proef.snapshot["recept"]["notes"], "Bron: Excel van de bakker")

    def test_gewone_opslag_zonder_notities_laat_ze_staan(self) -> None:
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        body = self._structuur("70")
        body["loaded_updated_at"] = self.brood.updated_at.isoformat()
        r = self._post("api_recipe_structure_update", [self.brood.pk], body)
        self.assertEqual(r.status_code, 200, r.content)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.notes, "Bron: Excel van de bakker")

    def test_meegestuurde_notities_winnen(self) -> None:
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        body = self._structuur("70")
        body["loaded_updated_at"] = self.brood.updated_at.isoformat()
        body["notes"] = ""
        r = self._post("api_recipe_structure_update", [self.brood.pk], body)
        self.assertEqual(r.status_code, 200, r.content)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.notes, "")


class DemoWeigeringTests(SimpleTestCase):
    def test_json_weigering_heeft_een_leesbare_fout(self) -> None:
        verzoek: HttpRequest = RequestFactory().post(
            "/recipes/api/ingredients/1/update/", "{}", content_type="application/json"
        )
        mw = DemoReadOnlyMiddleware(lambda r: None)  # type: ignore[arg-type,return-value]
        antwoord = mw._block_write(verzoek)
        self.assertEqual(antwoord.status_code, 403)
        data = json.loads(antwoord.content)
        self.assertIn("demo-omgeving", data["error"])
        self.assertEqual(data["error"], data["detail"])
