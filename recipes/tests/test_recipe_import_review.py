"""Tests voor de review-API (COMMIT_8): ophalen + bewerken van raw_parse.

Dekt: GET geeft recepten + childs + vlaggen + naam-conflict (tenant-gescopt),
edit_ingredient lost de bloem-vlag op, resolve_flag slaat de resolutie op,
resolve_conflict slaat de beslissing op, ongeldige edit -> 400 (raw_parse
onveranderd), superuser-gate.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe
from recipes.models_import import RecipeImport
from recipes.services.recipe_import.review import _register_child_index, build_review
from recipes.tests.recipe_import_factories import (
    _deduped_child,
    _flour,
    _liquid,
    _raw_parse,
    _recipe_node,
)


class RecipeImportReviewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("rev_super", "rev@x.nl", "pw123456")
        self.su = Client()
        self.su.force_login(self.superuser)
        self.imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="zaterdag.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=_raw_parse(),
        )
        self.review_url = reverse("recipes:recipe_import_review", args=[self.imp.pk])
        self.edit_url = reverse("recipes:recipe_import_edit", args=[self.imp.pk])

    def _patch(self, payload: dict[str, Any]) -> Any:
        return self.su.patch(
            self.edit_url, data=json.dumps(payload), content_type="application/json"
        )

    def test_get_geeft_recepten_vlaggen_en_naam_conflict(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Testbrood")

        resp = self.su.get(self.review_url)

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(len(body["recipes"]), 1)
        self.assertEqual(len(body["flags"]), 2)
        self.assertTrue(body["recipes"][0]["name_conflict"])

    def test_naam_conflict_is_tenant_gescopt(self) -> None:
        # Recept met dezelfde naam in de ANDERE tenant telt niet als conflict.
        Recipe.objects.create(tenant=self.other_tenant, name="Testbrood")

        body = self.su.get(self.review_url).json()
        self.assertFalse(body["recipes"][0]["name_conflict"])

    def test_edit_ingredient_lost_bloem_vlag_op(self) -> None:
        resp = self._patch(
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "percentage": 40,
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse["recipes"][0]["ingredients"][1]["percentage"], 40)
        flour_flags = [f for f in self.imp.raw_parse["flags"] if f["kind"] == "flour_sum"]
        self.assertEqual(flour_flags, [])

    def test_resolve_flag_slaat_resolutie_op(self) -> None:
        resp = self._patch({"action": "resolve_flag", "flag_index": 1, "resolution": "keep_apart"})

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse["flags"][1]["resolution"], "keep_apart")

    def test_resolve_conflict_hernoemt_recept_direct(self) -> None:
        # Hernoemen is een DIRECTE in-place hernoem: de naam verandert meteen, geen uitgestelde
        # rename:-markering meer (de oude naam komt zo ook vrij).
        resp = self._patch(
            {
                "action": "resolve_conflict",
                "recipe_index": 0,
                "conflict_resolution": "rename",
                "new_name": "Testbrood (import)",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        recipe = self.imp.raw_parse["recipes"][0]
        self.assertEqual(recipe["name"], "Testbrood (import)")
        self.assertNotIn("conflict_resolution", recipe)

    def test_resolve_conflict_rename_zonder_conflict(self) -> None:
        # Hernoemen staat voor ELK recept open (potlood naast de naam), niet enkel bij een
        # conflict: een recept met een schone naam mag de AI-naam gewoon bijschaven.
        resp = self._patch(
            {
                "action": "resolve_conflict",
                "recipe_index": 0,
                "conflict_resolution": "rename",
                "new_name": "Mijn eigen naam",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse["recipes"][0]["name"], "Mijn eigen naam")

    def test_resolve_conflict_rename_naar_bestaand_recept_400(self) -> None:
        # Fail-closed: hernoemen naar een naam die al een tenant-recept is weigert; de naam blijft
        # ongemoeid. Genormaliseerd, dus spatie/hoofdletter doet er niet toe.
        Recipe.objects.create(tenant=self.tenant, name="Wit Brood")

        resp = self._patch(
            {
                "action": "resolve_conflict",
                "recipe_index": 0,
                "conflict_resolution": "rename",
                "new_name": "witbrood",
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse["recipes"][0]["name"], "Testbrood")  # ongemoeid

    def test_resolve_conflict_rename_collision_is_tenant_gescopt(self) -> None:
        # Een gelijknamig recept in de ANDERE tenant blokkeert het hernoemen niet.
        Recipe.objects.create(tenant=self.other_tenant, name="Andermans")

        resp = self._patch(
            {
                "action": "resolve_conflict",
                "recipe_index": 0,
                "conflict_resolution": "rename",
                "new_name": "Andermans",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse["recipes"][0]["name"], "Andermans")

    def test_resolve_component_conflict_hernoemt_en_herbedraadt_ouder(self) -> None:
        # Directe component-hernoem: de naam verandert én elke verwijzing verhuist mee - de
        # ouder-link (child_name) en de boom-index - zodat de opbouw-boom niet breekt.
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000)])
        recipe["components"] = [{"child_name": "Soaker", "role": "voorbereiding"}]
        soaker = _recipe_node("Soaker", [_flour("Zaden", 100)])
        child = _deduped_child("Soaker", defined=True)
        self._set_raw(
            {"recipes": [recipe], "components": [soaker], "children": [child], "flags": []}
        )

        resp = self._patch(
            {
                "action": "resolve_component_conflict",
                "component_name": "Soaker",
                "conflict_resolution": "rename",
                "new_name": "Soaker (import)",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        self.assertEqual(raw["components"][0]["name"], "Soaker (import)")
        # ouder wijst nu naar de nieuwe naam (geen dangling kind)
        self.assertEqual(raw["recipes"][0]["components"][0]["child_name"], "Soaker (import)")
        # boom-index verhuisde mee
        self.assertEqual(raw["children"][0]["canonical_name"], "Soaker (import)")
        self.assertEqual(raw["children"][0]["normalized"], "soaker(import)")

    def test_component_hernoemen_maakt_oude_naam_vrij(self) -> None:
        # De kern-bug uit het screenshot: na hernoemen komt de oude naam vrij, zodat je een NIEUW
        # subrecept met precies die oude naam kunt aanmaken (eerder botste dat op de bezette naam).
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000), _flour("Roggemeel", 326)])
        roggedesem = _recipe_node("Roggedesem", [_flour("Rogge", 65)])
        child = _deduped_child("Roggedesem", defined=True)
        self._set_raw(
            {"recipes": [recipe], "components": [roggedesem], "children": [child], "flags": []}
        )

        rename = self._patch(
            {
                "action": "resolve_component_conflict",
                "component_name": "Roggedesem",
                "conflict_resolution": "rename",
                "new_name": "Rogge Voordeeg",
            }
        )
        self.assertEqual(rename.status_code, 200)

        # Oude naam 'Roggedesem' is nu vrij: een nieuw subrecept ermee mag (was 400 vóór de fix).
        group = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [1],
                "component_name": "Roggedesem",
            }
        )

        self.assertEqual(group.status_code, 200)
        self.imp.refresh_from_db()
        names = {c["name"] for c in self.imp.raw_parse["components"]}
        self.assertEqual(names, {"Rogge Voordeeg", "Roggedesem"})

    def test_resolve_component_conflict_onbekende_naam_400_raw_ongemoeid(self) -> None:
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000)])
        self._set_raw({"recipes": [recipe], "components": [], "children": [], "flags": []})
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {
                "action": "resolve_component_conflict",
                "component_name": "Bestaatniet",
                "conflict_resolution": "rename",
                "new_name": "X",
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd

    def test_resolve_component_conflict_rename_naar_bestaand_recept_400(self) -> None:
        # Genormaliseerd ('soakerbestaand') botst met het tenant-recept, ondanks andere
        # spatie/hoofdletter -> de vergelijking gaat via normalize_name.
        Recipe.objects.create(tenant=self.tenant, name="Soaker Bestaand")
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000)])
        soaker = _recipe_node("Soaker", [_flour("Zaden", 100)])
        self._set_raw({"recipes": [recipe], "components": [soaker], "children": [], "flags": []})

        resp = self._patch(
            {
                "action": "resolve_component_conflict",
                "component_name": "Soaker",
                "conflict_resolution": "rename",
                "new_name": "soakerbestaand",
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        # fail-closed: de naam blijft ongemoeid (conflict niet alleen verschoven).
        self.assertEqual(self.imp.raw_parse["components"][0]["name"], "Soaker")

    def test_resolve_component_conflict_collision_is_tenant_gescopt(self) -> None:
        # Een gelijknamig recept in de ANDERE tenant blokkeert het hernoemen niet.
        Recipe.objects.create(tenant=self.other_tenant, name="Andermans")
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000)])
        soaker = _recipe_node("Soaker", [_flour("Zaden", 100)])
        self._set_raw({"recipes": [recipe], "components": [soaker], "children": [], "flags": []})

        resp = self._patch(
            {
                "action": "resolve_component_conflict",
                "component_name": "Soaker",
                "conflict_resolution": "rename",
                "new_name": "Andermans",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse["components"][0]["name"], "Andermans")

    def test_ongeldige_edit_400_en_raw_parse_onveranderd(self) -> None:
        before = self.imp.raw_parse
        resp = self._patch(
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 0,
                "percentage": -5,
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)

    def test_onbekende_index_400(self) -> None:
        resp = self._patch(
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 99,
                "percentage": 40,
            }
        )
        self.assertEqual(resp.status_code, 400)

    def test_mark_soak_slaat_weekwater_op(self) -> None:
        resp = self._patch(
            {"action": "mark_soak", "recipe_index": 0, "ingredient_index": 2, "is_soak": True}
        )
        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertTrue(self.imp.raw_parse["recipes"][0]["ingredients"][2]["is_soak"])

    def test_correctie_telt_alleen_bij_veld_edit(self) -> None:
        self.assertEqual(self.imp.correction_count, 0)
        self._patch(
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "percentage": 40,
            }
        )
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.correction_count, 1)
        # Een weekwater-markering is een keuze, geen parse-correctie -> telt niet mee.
        self._patch(
            {"action": "mark_soak", "recipe_index": 0, "ingredient_index": 2, "is_soak": True}
        )
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.correction_count, 1)

    def test_niet_superuser_403(self) -> None:
        resp = self.client.get(self.review_url)
        self.assertIn(resp.status_code, (302, 403))

    # --- move_under: re-parent + promotie + cyclus-guard (nesting-COMMIT_4) ---

    def _set_raw(self, raw: dict[str, Any]) -> None:
        self.imp.raw_parse = raw
        self.imp.save(update_fields=["raw_parse"])

    def test_move_under_promoot_platte_desem_en_verhuist(self) -> None:
        cereal = _recipe_node(
            "Cereal",
            [
                _flour("Tarwebloem", 1000),
                {
                    "ingredient_name": "Rogge desem",
                    "percentage": None,
                    "amount_grams": 157,
                    "unit": "g",
                    "is_flour": False,
                    "role": "leaven",
                    "source_text": "Rogge desem 157",
                    "confidence": "hoog",
                },
            ],
        )
        cereal["components"] = [{"child_name": "Voordeeg", "role": "voorbereiding"}]
        voordeeg = _recipe_node("Voordeeg", [_flour("Tarwebloem", 200), _liquid("Water", 200)])
        self._set_raw({"recipes": [cereal], "components": [voordeeg], "children": [], "flags": []})

        resp = self._patch(
            {"action": "move_under", "child_name": "Rogge desem", "new_parent_name": "Voordeeg"}
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        # Promotie: de platte leaven-rij is weg uit Cereal en bestaat nu als component.
        self.assertEqual(
            [i["ingredient_name"] for i in raw["recipes"][0]["ingredients"]], ["Tarwebloem"]
        )
        self.assertIn("Rogge desem", [c["name"] for c in raw["components"]])
        # Verhuizing: de Voordeeg-component linkt nu naar Rogge desem.
        voordeeg_c = next(c for c in raw["components"] if c["name"] == "Voordeeg")
        self.assertEqual([li["child_name"] for li in voordeeg_c["components"]], ["Rogge desem"])
        self.assertEqual(self.imp.correction_count, 1)

    def test_move_under_cyclus_geweigerd_en_raw_ongewijzigd(self) -> None:
        voordeeg = _recipe_node("Voordeeg", [_flour("Tarwebloem", 200)])
        voordeeg["components"] = [{"child_name": "Rogge desem", "role": "voorbereiding"}]
        desem = _recipe_node("Rogge desem", [_flour("Roggemeel", 100)])
        cereal = _recipe_node("Cereal", [_flour("Tarwebloem", 1000)])
        cereal["components"] = [{"child_name": "Voordeeg", "role": "voorbereiding"}]
        self._set_raw(
            {"recipes": [cereal], "components": [voordeeg, desem], "children": [], "flags": []}
        )
        before = json.loads(json.dumps(self.imp.raw_parse))

        # Voordeeg onder z'n eigen nakomeling (Rogge desem) zetten = cyclus.
        resp = self._patch(
            {"action": "move_under", "child_name": "Voordeeg", "new_parent_name": "Rogge desem"}
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd
        self.assertEqual(self.imp.correction_count, 0)

    def test_move_under_onbekende_ouder_400(self) -> None:
        cereal = _recipe_node("Cereal", [_flour("Tarwebloem", 1000)])
        voordeeg = _recipe_node("Voordeeg", [_flour("Tarwebloem", 200)])
        self._set_raw({"recipes": [cereal], "components": [voordeeg], "children": [], "flags": []})

        resp = self._patch(
            {"action": "move_under", "child_name": "Voordeeg", "new_parent_name": "Bestaat niet"}
        )
        self.assertEqual(resp.status_code, 400)

    def test_move_under_gepromote_knoop_verschijnt_in_boom(self) -> None:
        # Regressie voor het latente gat (Tripwire 2026-06-18): een via move_under
        # gepromoveerd plat ingredient moet ZICHTBAAR worden in de OPBOUW-boom, niet alleen
        # in raw["components"] belanden. Promoot direct onder het eigen recept, zodat de
        # zichtbaarheid puur aan de nieuwe children-index-entry hangt.
        cereal = _recipe_node(
            "Cereal",
            [
                _flour("Tarwebloem", 1000),
                {
                    "ingredient_name": "Rogge desem",
                    "percentage": None,
                    "amount_grams": 157,
                    "unit": "g",
                    "is_flour": False,
                    "role": "leaven",
                    "source_text": "Rogge desem 157",
                    "confidence": "hoog",
                },
            ],
        )
        self._set_raw({"recipes": [cereal], "components": [], "children": [], "flags": []})

        resp = self._patch(
            {"action": "move_under", "child_name": "Rogge desem", "new_parent_name": "Cereal"}
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        tree = build_review(self.imp)["recipes"][0]["tree"]
        self.assertIn("Rogge desem", [node["canonical_name"] for node in tree])

    def test_register_child_index_idempotent(self) -> None:
        # Twee keer dezelfde naam indexeren = één entry, variants/referencing aangevuld
        # zonder duplicaat (anders spook-knopen in de boom bij group/promote).
        raw: dict[str, Any] = {"children": []}
        _register_child_index(raw, "Voordeeg", referencing="Cereal")
        _register_child_index(raw, "Voordeeg", referencing="Spelt")

        self.assertEqual(len(raw["children"]), 1)
        entry = raw["children"][0]
        self.assertTrue(entry["defined"])
        self.assertEqual(entry["variants"], ["Voordeeg"])
        self.assertEqual(entry["referencing"], ["Cereal", "Spelt"])

    # delete_child-tests staan in test_recipe_import_review_edit.py (ADR-0007 size-split).

    # --- group_to_component: regels samenvoegen tot een nieuw subrecept (COMMIT_2) ---

    def _grouping_recipe(self) -> dict[str, Any]:
        return _recipe_node(
            "Pain aux Germe",
            [
                _flour("Tarwebloem", 1000),
                _flour("Roggemeel", 200),
                _liquid("Water", 700),
                _flour("Voordeeg-bloem", 150),
                _liquid("Voordeeg-water", 150),
            ],
        )

    def test_group_to_component_voegt_regels_samen_en_toont_in_boom(self) -> None:
        self._set_raw(
            {"recipes": [self._grouping_recipe()], "components": [], "children": [], "flags": []}
        )

        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [3, 4],
                "component_name": "Voordeeg",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        # De gekozen regels zijn weg uit het hoofdrecept.
        self.assertEqual(
            [i["ingredient_name"] for i in raw["recipes"][0]["ingredients"]],
            ["Tarwebloem", "Roggemeel", "Water"],
        )
        # Nieuw component met die regels + children-index-entry + link onder het hoofdrecept.
        voordeeg = next(c for c in raw["components"] if c["name"] == "Voordeeg")
        self.assertEqual(
            [i["ingredient_name"] for i in voordeeg["ingredients"]],
            ["Voordeeg-bloem", "Voordeeg-water"],
        )
        self.assertIn("Voordeeg", [c["canonical_name"] for c in raw["children"]])
        self.assertEqual([li["child_name"] for li in raw["recipes"][0]["components"]], ["Voordeeg"])
        # Zichtbaar in de OPBOUW-boom.
        tree = build_review(self.imp)["recipes"][0]["tree"]
        self.assertIn("Voordeeg", [node["canonical_name"] for node in tree])
        self.assertEqual(self.imp.correction_count, 1)

    def test_group_to_component_default_rol_voorbereiding(self) -> None:
        # Zonder component_role: voordeeg (de bestaande knop). Component én link rol voorbereiding.
        self._set_raw(
            {"recipes": [self._grouping_recipe()], "components": [], "children": [], "flags": []}
        )
        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [3, 4],
                "component_name": "Voordeeg",
            }
        )
        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        voordeeg = next(c for c in raw["components"] if c["name"] == "Voordeeg")
        self.assertEqual(voordeeg["role"], "voorbereiding")
        link = raw["recipes"][0]["components"][0]
        self.assertEqual(link["role"], "voorbereiding")

    def test_group_to_component_afwerking_rol(self) -> None:
        # De toevoeging-knop: rol afwerking belandt op zowel het component als de link, zodat
        # confirm 'm in de categorie Afwerking zet (zaden over een brood, een laklaag).
        self._set_raw(
            {"recipes": [self._grouping_recipe()], "components": [], "children": [], "flags": []}
        )
        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [3, 4],
                "component_name": "Zaden-topping",
                "component_role": "afwerking",
            }
        )
        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        topping = next(c for c in raw["components"] if c["name"] == "Zaden-topping")
        self.assertEqual(topping["role"], "afwerking")
        link = raw["recipes"][0]["components"][0]
        self.assertEqual(link["role"], "afwerking")

    def test_group_to_component_ongeldige_rol_400(self) -> None:
        # De buitendeur beperkt de rol tot voorbereiding/afwerking; iets anders -> nette 400.
        self._set_raw(
            {"recipes": [self._grouping_recipe()], "components": [], "children": [], "flags": []}
        )
        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [3, 4],
                "component_name": "Mix",
                "component_role": "basisdeeg",
            }
        )
        self.assertEqual(resp.status_code, 400)

    def test_group_to_component_niet_aaneengesloten_indices(self) -> None:
        self._set_raw(
            {"recipes": [self._grouping_recipe()], "components": [], "children": [], "flags": []}
        )

        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [0, 2, 4],
                "component_name": "Mix",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        # Aflopend poppen: exact regels 0, 2 en 4 weg; 1 en 3 blijven.
        self.assertEqual(
            [i["ingredient_name"] for i in raw["recipes"][0]["ingredients"]],
            ["Roggemeel", "Voordeeg-bloem"],
        )
        mix = next(c for c in raw["components"] if c["name"] == "Mix")
        self.assertEqual(
            [i["ingredient_name"] for i in mix["ingredients"]],
            ["Tarwebloem", "Water", "Voordeeg-water"],
        )

    def test_group_to_component_lege_selectie_400(self) -> None:
        self._set_raw(
            {"recipes": [self._grouping_recipe()], "components": [], "children": [], "flags": []}
        )

        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [],
                "component_name": "Voordeeg",
            }
        )
        self.assertEqual(resp.status_code, 400)

    def test_group_to_component_onbekende_index_400_raw_ongemoeid(self) -> None:
        self._set_raw(
            {"recipes": [self._grouping_recipe()], "components": [], "children": [], "flags": []}
        )
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [0, 99],
                "component_name": "Voordeeg",
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd
        self.assertEqual(self.imp.correction_count, 0)

    def test_group_to_component_botsende_naam_400_raw_ongemoeid(self) -> None:
        recipe = self._grouping_recipe()
        bestaand = _recipe_node("Bestaand voordeeg", [_flour("Tarwebloem", 100)])
        self._set_raw(
            {
                "recipes": [recipe],
                "components": [bestaand],
                "children": [],
                "flags": [],
            }
        )
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [3, 4],
                "component_name": "Bestaand voordeeg",
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd

    # --- delete_ingredients + beheerde geen-bloem-waarschuwing (COMMIT_3) ---

    def test_delete_ingredients_verwijdert_regels(self) -> None:
        recipe = _recipe_node(
            "Brood",
            [_flour("Bloem", 1000), _liquid("Water", 700), _liquid("Olie", 50)],
        )
        self._set_raw({"recipes": [recipe], "components": [], "children": [], "flags": []})

        resp = self._patch(
            {"action": "delete_ingredients", "recipe_index": 0, "ingredient_indices": [2]}
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertEqual(
            [i["ingredient_name"] for i in self.imp.raw_parse["recipes"][0]["ingredients"]],
            ["Bloem", "Water"],
        )
        self.assertEqual(self.imp.correction_count, 1)

    def test_delete_laatste_bloem_zet_geen_bloem_vlag(self) -> None:
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000), _liquid("Water", 700)])
        self._set_raw({"recipes": [recipe], "components": [], "children": [], "flags": []})

        resp = self._patch(
            {"action": "delete_ingredients", "recipe_index": 0, "ingredient_indices": [0]}
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        flags = build_review(self.imp)["flags"]
        geen_bloem = [f for f in flags if f["kind"] == "geen_bloem" and f["subject"] == "Brood"]
        self.assertEqual(len(geen_bloem), 1)

    def test_geen_bloem_vlag_verdwijnt_zodra_bloem_terugkomt(self) -> None:
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000), _liquid("Water", 700)])
        self._set_raw({"recipes": [recipe], "components": [], "children": [], "flags": []})
        # Eerst de bloem weg -> vlag verschijnt.
        self._patch({"action": "delete_ingredients", "recipe_index": 0, "ingredient_indices": [0]})
        self.imp.refresh_from_db()
        self.assertTrue(any(f["kind"] == "geen_bloem" for f in self.imp.raw_parse["flags"]))

        # De resterende (water-)regel als bloem markeren -> beheerde opruiming.
        resp = self._patch(
            {
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 0,
                "is_flour": True,
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        self.assertFalse(any(f["kind"] == "geen_bloem" for f in self.imp.raw_parse["flags"]))

    def test_delete_ingredients_onbekende_index_400_raw_ongemoeid(self) -> None:
        recipe = _recipe_node("Brood", [_flour("Bloem", 1000), _liquid("Water", 700)])
        self._set_raw({"recipes": [recipe], "components": [], "children": [], "flags": []})
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {"action": "delete_ingredients", "recipe_index": 0, "ingredient_indices": [0, 99]}
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd
        self.assertEqual(self.imp.correction_count, 0)

    # --- edit_component_ingredient: een SUBRECEPT-regel bewerken (geadresseerd op naam) ---

    def _raw_met_subrecept(self) -> dict[str, Any]:
        """Een hoofdrecept dat een subrecept (Voordeeg) aanroept; de component leeft in
        raw["components"] met eigen bewerkbare ingredient-regels."""
        recipe = _recipe_node("Brood", [_flour("Tarwebloem", 1000), _liquid("Water", 700)])
        recipe["components"] = [{"child_name": "Voordeeg", "role": "voorbereiding"}]
        voordeeg = _recipe_node(
            "Voordeeg", [_flour("Roggemeel", 150), _liquid("Voordeeg-water", 150)]
        )
        return {
            "recipes": [recipe],
            "components": [voordeeg],
            "children": [_deduped_child("Voordeeg", defined=True)],
            "flags": [],
        }

    def test_edit_component_ingredient_naam(self) -> None:
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "edit_component_ingredient",
                "component_name": "Voordeeg",
                "ingredient_index": 0,
                "ingredient_name": "  Roggemeel volkoren  ",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        voordeeg = next(c for c in self.imp.raw_parse["components"] if c["name"] == "Voordeeg")
        # De buitendeur strips de naam; alleen DEZE regel verandert.
        self.assertEqual(voordeeg["ingredients"][0]["ingredient_name"], "Roggemeel volkoren")
        self.assertEqual(voordeeg["ingredients"][1]["ingredient_name"], "Voordeeg-water")
        self.assertEqual(self.imp.correction_count, 1)

    def test_edit_component_ingredient_bloem_toggle(self) -> None:
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "edit_component_ingredient",
                "component_name": "Voordeeg",
                "ingredient_index": 1,
                "is_flour": True,
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        voordeeg = next(c for c in self.imp.raw_parse["components"] if c["name"] == "Voordeeg")
        self.assertTrue(voordeeg["ingredients"][1]["is_flour"])

    def test_edit_component_ingredient_gram(self) -> None:
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "edit_component_ingredient",
                "component_name": "Voordeeg",
                "ingredient_index": 1,
                "amount_grams": 175,
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        voordeeg = next(c for c in self.imp.raw_parse["components"] if c["name"] == "Voordeeg")
        self.assertEqual(voordeeg["ingredients"][1]["amount_grams"], 175)

    def test_edit_component_ingredient_onbekend_subrecept_400(self) -> None:
        self._set_raw(self._raw_met_subrecept())
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {
                "action": "edit_component_ingredient",
                "component_name": "Bestaat niet",
                "ingredient_index": 0,
                "ingredient_name": "X",
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd
        self.assertEqual(self.imp.correction_count, 0)

    def test_edit_component_ingredient_onbekende_index_400(self) -> None:
        self._set_raw(self._raw_met_subrecept())
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {
                "action": "edit_component_ingredient",
                "component_name": "Voordeeg",
                "ingredient_index": 99,
                "ingredient_name": "X",
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd
        self.assertEqual(self.imp.correction_count, 0)

    def test_edit_component_ingredient_zonder_veld_400(self) -> None:
        # Buitendeur: edit zonder een te wijzigen veld -> nette 400 (geen no-op-correctie).
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "edit_component_ingredient",
                "component_name": "Voordeeg",
                "ingredient_index": 0,
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.correction_count, 0)

    # --- mark_component_soak / delete_component_ingredients / group_component_to_subrecipe ---

    def test_mark_component_soak_markeert_weekwater(self) -> None:
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "mark_component_soak",
                "component_name": "Voordeeg",
                "ingredient_index": 1,
                "is_soak": True,
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        voordeeg = next(c for c in self.imp.raw_parse["components"] if c["name"] == "Voordeeg")
        self.assertTrue(voordeeg["ingredients"][1]["is_soak"])
        # Weekwater is geen parse-correctie (spiegelt mark_soak): teller blijft 0.
        self.assertEqual(self.imp.correction_count, 0)

    def test_delete_component_ingredients_verwijdert_regels(self) -> None:
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "delete_component_ingredients",
                "component_name": "Voordeeg",
                "ingredient_indices": [0],
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        voordeeg = next(c for c in self.imp.raw_parse["components"] if c["name"] == "Voordeeg")
        self.assertEqual(
            [i["ingredient_name"] for i in voordeeg["ingredients"]], ["Voordeeg-water"]
        )
        self.assertEqual(self.imp.correction_count, 1)

    def test_delete_component_ingredients_onbekende_index_400_raw_ongemoeid(self) -> None:
        self._set_raw(self._raw_met_subrecept())
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {
                "action": "delete_component_ingredients",
                "component_name": "Voordeeg",
                "ingredient_indices": [0, 99],
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd
        self.assertEqual(self.imp.correction_count, 0)

    def test_group_component_to_subrecipe_nest_genest_subrecept(self) -> None:
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "group_component_to_subrecipe",
                "component_name": "Voordeeg",
                "ingredient_indices": [0],
                "new_component_name": "Zuurdesem",
            }
        )

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        voordeeg = next(c for c in raw["components"] if c["name"] == "Voordeeg")
        # De gekozen regel is weg uit het bron-subrecept en zit nu in het nieuwe component.
        self.assertEqual(
            [i["ingredient_name"] for i in voordeeg["ingredients"]], ["Voordeeg-water"]
        )
        zuurdesem = next(c for c in raw["components"] if c["name"] == "Zuurdesem")
        self.assertEqual([i["ingredient_name"] for i in zuurdesem["ingredients"]], ["Roggemeel"])
        # Genest ONDER het bron-subrecept (grandchild), niet onder het hoofdrecept.
        self.assertEqual([li["child_name"] for li in voordeeg["components"]], ["Zuurdesem"])
        self.assertEqual(self.imp.correction_count, 1)

    def test_group_component_to_subrecipe_botsende_naam_400_raw_ongemoeid(self) -> None:
        self._set_raw(self._raw_met_subrecept())
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch(
            {
                "action": "group_component_to_subrecipe",
                "component_name": "Voordeeg",
                "ingredient_indices": [0],
                "new_component_name": "Voordeeg",  # bestaat al
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)  # fail-closed: niets gemuteerd
        self.assertEqual(self.imp.correction_count, 0)

    def test_component_actie_onbekend_subrecept_400(self) -> None:
        self._set_raw(self._raw_met_subrecept())

        resp = self._patch(
            {
                "action": "delete_component_ingredients",
                "component_name": "Bestaat niet",
                "ingredient_indices": [0],
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.correction_count, 0)
