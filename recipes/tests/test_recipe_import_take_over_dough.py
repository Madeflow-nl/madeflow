"""Tests voor de "neem deeg over"-flow (koppel-gewicht FASE 2, COMMIT_5).

`build_review` levert per recept een `structure_suggestion` (score + diff), apart van
het exacte-naam `match_suggestion`. De `take_over_dough`-review-actie koppelt de
gedeelde sublagen aan het bestaande recept (raw["links"]) zodat confirm ze niet
dupliceert; fail-closed bij een vreemd/ander-tenant of niet-matchend recept.

Schone, verse tenants (de default-tenant draagt seed-recepten).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import TestCase

from core.models import Tenant
from recipes.models import Recipe
from recipes.models_import import RecipeImport
from recipes.services.recipe_create import create_recipe
from recipes.services.recipe_import.match import normalize_name
from recipes.services.recipe_import.review import ReviewEditError, apply_edit, build_review
from recipes.tests.recipe_import_factories import _deduped_child, _ingredient, _recipe_node
from recipes.tests.test_structure_match import (
    _build_liberte,
    _clean_tenant,
    _ing_g,
    _seed_ingredients,
)


def _pain_germe_raw() -> dict[str, Any]:
    """raw_parse: Pain Germé = Liberté-deeg (water 54,5 i.p.v. 53) + extra Soaker."""
    voordeeg = _recipe_node(
        "Voordeeg", [_ingredient("Speltbloem", 100, is_flour=True), _ingredient("Water", 100)]
    )
    voordeeg["components"] = [{"child_name": "Desem", "role": "voorbereiding"}]
    desem = _recipe_node(
        "Desem", [_ingredient("Roggemeel", 100, is_flour=True), _ingredient("Water", 50)]
    )
    soaker = _recipe_node("Soaker", [_ingredient("Lijnzaad", 100)])
    pain = _recipe_node(
        "Pain Germé",
        [
            _ingredient("Tarwebloem", 100, is_flour=True),
            _ingredient("Water", 54.5),
            _ingredient("Zout", 2),
        ],
    )
    pain["components"] = [
        {"child_name": "Voordeeg", "role": "voorbereiding"},
        {"child_name": "Soaker", "role": "voorbereiding"},
    ]
    return {
        "recipes": [pain],
        "components": [voordeeg, desem, soaker],
        "children": [
            _deduped_child("Voordeeg", defined=True),
            _deduped_child("Desem", defined=True),
            _deduped_child("Soaker", defined=True),
        ],
        "flags": [],
    }


class TakeOverDoughTests(TestCase):
    def setUp(self) -> None:
        self.tenant = _clean_tenant("tod")
        _seed_ingredients(self.tenant)
        self.liberte = _build_liberte(self.tenant)
        self.voordeeg = Recipe.objects.for_tenant(self.tenant).get(name="Spelt Voordeeg")
        self.desem = Recipe.objects.for_tenant(self.tenant).get(name="Spelt Desem")
        self.imp = self._imp(self.tenant, _pain_germe_raw())

    def _imp(self, tenant: Tenant, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def test_structure_suggestion_in_payload(self) -> None:
        sug = build_review(self.imp)["recipes"][0]["structure_suggestion"]
        self.assertIsNotNone(sug)
        assert sug is not None
        self.assertEqual(sug["recipe_name"], "Liberté")
        self.assertGreaterEqual(sug["score"], 70)
        self.assertIn("Soaker", sug["diff"]["extra_components"])

    def test_take_over_dough_koppelt_gedeelde_lagen(self) -> None:
        apply_edit(
            self.imp,
            {"action": "take_over_dough", "recipe_index": 0, "existing_recipe_id": self.liberte.id},
        )
        self.imp.refresh_from_db()
        links = self.imp.raw_parse["links"]
        # De gedeelde sublagen wijzen naar de bestaande subrecepten (geen dubbele bij confirm).
        self.assertEqual(links[normalize_name("Voordeeg")], self.voordeeg.id)
        self.assertEqual(links[normalize_name("Desem")], self.desem.id)
        # De extra soaker blijft nieuw (niet gekoppeld).
        self.assertNotIn(normalize_name("Soaker"), links)

    def test_take_over_dough_cross_tenant_geweigerd(self) -> None:
        other = _clean_tenant("tod-other")
        _seed_ingredients(other)
        other_liberte = _build_liberte(other)
        with self.assertRaises(ReviewEditError):
            apply_edit(
                self.imp,
                {
                    "action": "take_over_dough",
                    "recipe_index": 0,
                    "existing_recipe_id": other_liberte.id,  # recept van een ANDERE tenant
                },
            )
        self.imp.refresh_from_db()
        self.assertNotIn("links", self.imp.raw_parse)

    def test_take_over_dough_zonder_match_geweigerd(self) -> None:
        # Een plat brood zonder subrecepten: geen deeg om over te nemen -> nette fout.
        stok = create_recipe(
            tenant=self.tenant,
            name="Stokbrood",
            final_weight=None,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            ingredients=[
                _ing_g("Tarwebloem", "1000", is_flour=True, order=0),
                _ing_g("Water", "600", order=1),
            ],
        )
        with self.assertRaises(ReviewEditError):
            apply_edit(
                self.imp,
                {"action": "take_over_dough", "recipe_index": 0, "existing_recipe_id": stok.id},
            )
