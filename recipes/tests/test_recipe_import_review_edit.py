"""Tests voor de structuur-mutaties op een los sub-recept (afgesplitst van
`test_recipe_import_review.py` onder de ADR-0007 size-backstop).

Dekt `delete_child`: een los sub-recept (bv. een als starter herkende 'Rogge desem' die
nergens in de opbouw-boom hangt) helemaal weghalen - boom-index + component + links +
ouder-verwijzingen + de platte (starter-)regel die 'm voedt. Het koppelen-onder-een-recept
leunt op de al-geteste `move_under` (zie `test_recipe_import_review.py`).
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models_import import RecipeImport
from recipes.tests.recipe_import_factories import _deduped_child, _flour, _raw_parse, _recipe_node


class DeleteChildTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("rev_edit_super", "re@x.nl", "pw123456")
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
        self.edit_url = reverse("recipes:recipe_import_edit", args=[self.imp.pk])

    def _patch(self, payload: dict[str, Any]) -> Any:
        return self.su.patch(
            self.edit_url, data=json.dumps(payload), content_type="application/json"
        )

    def _set_raw(self, raw: dict[str, Any]) -> None:
        self.imp.raw_parse = raw
        self.imp.save(update_fields=["raw_parse"])

    def _starter_row(self) -> dict[str, Any]:
        return {
            "ingredient_name": "Rogge desem",
            "percentage": None,
            "amount_grams": 157,
            "unit": "g",
            "is_flour": False,
            "role": "leaven",
            "source_text": "Rogge desem 157",
            "confidence": "hoog",
        }

    def test_delete_child_haalt_los_subrecept_en_starter_regel_weg(self) -> None:
        # Los sub-recept (undefined starter, nergens in de boom): verwijderen haalt zowel de
        # boom-index-entry als de platte regel uit het recept, zodat 'm niet terugkomt.
        cereal = _recipe_node("Cereal", [_flour("Tarwebloem", 1000)])
        cereal["ingredients"].append(self._starter_row())
        self._set_raw(
            {
                "recipes": [cereal],
                "components": [],
                "children": [_deduped_child("Rogge desem", defined=False)],
                "flags": [],
            }
        )

        resp = self._patch({"action": "delete_child", "child_name": "Rogge desem"})

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        self.assertEqual(raw["children"], [])
        self.assertEqual(
            [i["ingredient_name"] for i in raw["recipes"][0]["ingredients"]], ["Tarwebloem"]
        )
        self.assertEqual(self.imp.correction_count, 1)

    def test_delete_child_defined_component_en_ouder_link_weg(self) -> None:
        # Defined component + een ouder-link: verwijderen haalt component, boom-index én de
        # dangling ouder-link weg (geen spook-knoop in de boom).
        cereal = _recipe_node("Cereal", [_flour("Tarwebloem", 1000)])
        cereal["components"] = [{"child_name": "Soaker", "role": "voorbereiding"}]
        soaker = _recipe_node("Soaker", [_flour("Zaden", 50)])
        self._set_raw(
            {
                "recipes": [cereal],
                "components": [soaker],
                "children": [_deduped_child("Soaker", defined=True)],
                "flags": [],
            }
        )

        resp = self._patch({"action": "delete_child", "child_name": "Soaker"})

        self.assertEqual(resp.status_code, 200)
        self.imp.refresh_from_db()
        raw = self.imp.raw_parse
        self.assertEqual(raw["components"], [])
        self.assertEqual(raw["children"], [])
        self.assertEqual(raw["recipes"][0].get("components", []), [])

    def test_delete_child_onbekend_400_raw_ongemoeid(self) -> None:
        cereal = _recipe_node("Cereal", [_flour("Tarwebloem", 1000)])
        self._set_raw({"recipes": [cereal], "components": [], "children": [], "flags": []})
        before = json.loads(json.dumps(self.imp.raw_parse))

        resp = self._patch({"action": "delete_child", "child_name": "Bestaat niet"})

        self.assertEqual(resp.status_code, 400)
        self.imp.refresh_from_db()
        self.assertEqual(self.imp.raw_parse, before)
        self.assertEqual(self.imp.correction_count, 0)
