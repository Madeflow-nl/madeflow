"""Tests voor de structuur-match service (koppel-gewicht FASE 2, COMMIT_4).

Golden: een geimporteerd Pain Germé = bestaand Liberté (hoofddeeg + voordeeg ->
desem) + een EXTRA Soaker. De service herkent dat als containment-match met een hoge
score, een "+ Soaker"-extra en een diff-regel voor de afwijkende hoofddeeg-water.
Verder: negatief geval (ander recept -> geen match), tenant-isolatie, leeg recept.

Alle recepten worden op verse, schone tenants gebouwd (de default-tenant draagt
seed-recepten uit een data-migratie - die zouden de assertions vervuilen).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import TestCase

from core.models import Tenant
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
)
from recipes.services.recipe_import.match import normalize_name
from recipes.services.recipe_import.structure_match import (
    SHOW_THRESHOLD,
    dough_links,
    existing_trees_for_tenant,
    find_structure_matches,
    tree_by_recipe_id,
)

_INGREDIENTS = [
    ("Tarwebloem", "bloem"),
    ("Water", "vloeistof"),
    ("Zout", "zout"),
    ("Speltbloem", "bloem"),
    ("Roggemeel", "bloem"),
    ("Lijnzaad", "overig"),
]


def _clean_tenant(slug: str) -> Tenant:
    """Een verse tenant zonder seed-recepten (anders dan de default `Tenant.load()`)."""
    return Tenant.objects.create(name=f"Bakkerij {slug}", slug=slug, domain=f"{slug}.nl")


def _seed_ingredients(tenant: Tenant) -> None:
    for name, cat in _INGREDIENTS:
        Ingredient.objects.get_or_create(tenant=tenant, name=name, defaults={"category": cat})


def _ing_g(name: str, grams: str, *, is_flour: bool = False, order: int = 0) -> IngredientInput:
    return IngredientInput(
        ingredient_name=name,
        amount_grams=Decimal(grams),
        input_mode="gram",
        is_flour=is_flour,
        display_order=order,
    )


def _imp_ing(name: str, pct: str, *, is_flour: bool = False) -> dict[str, Any]:
    return {"ingredient_name": name, "percentage": pct, "amount_grams": None, "is_flour": is_flour}


def _build_liberte(tenant: Tenant) -> Recipe:
    """Liberté: hoofddeeg (bloem 100 / water 53 / zout 2) + voordeeg (bloem 100 /
    water 100) -> desem (roggemeel 100 / water 50)."""
    desem = create_recipe(
        tenant=tenant,
        name="Spelt Desem",
        final_weight=None,
        production_loss=Decimal("0"),
        bake_loss=Decimal("0"),
        ingredients=[
            _ing_g("Roggemeel", "100", is_flour=True, order=0),
            _ing_g("Water", "50", order=1),
        ],
    )
    voordeeg = create_recipe_with_components(
        tenant=tenant,
        name="Spelt Voordeeg",
        final_weight=None,
        production_loss=Decimal("0"),
        bake_loss=Decimal("0"),
        ingredients=[
            _ing_g("Speltbloem", "100", is_flour=True, order=0),
            _ing_g("Water", "100", order=1),
        ],
        components=[
            ComponentInput(
                child_recipe_id=desem.id,
                role=ComponentRole.VOORBEREIDING,
                amount_grams=Decimal("150"),
                display_order=0,
            )
        ],
    )
    return create_recipe_with_components(
        tenant=tenant,
        name="Liberté",
        final_weight=None,
        production_loss=Decimal("0"),
        bake_loss=Decimal("0"),
        ingredients=[
            _ing_g("Tarwebloem", "1000", is_flour=True, order=0),
            _ing_g("Water", "530", order=1),
            _ing_g("Zout", "20", order=2),
        ],
        components=[
            ComponentInput(
                child_recipe_id=voordeeg.id,
                role=ComponentRole.VOORBEREIDING,
                amount_grams=Decimal("400"),
                display_order=0,
            )
        ],
    )


def _pain_germe_import() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Geimporteerd Pain Germé: zelfde hoofddeeg (water 54,5 i.p.v. 53) + zelfde
    voordeeg->desem + een EXTRA Soaker (lijnzaad, bloemloos)."""
    voordeeg = {
        "name": "Voordeeg",
        "ingredients": [_imp_ing("Speltbloem", "100", is_flour=True), _imp_ing("Water", "100")],
        "components": [{"child_name": "Desem", "role": "voorbereiding"}],
    }
    desem = {
        "name": "Desem",
        "ingredients": [_imp_ing("Roggemeel", "100", is_flour=True), _imp_ing("Water", "50")],
        "components": [],
    }
    soaker = {"name": "Soaker", "ingredients": [_imp_ing("Lijnzaad", "100")], "components": []}
    recipe = {
        "name": "Pain Germé",
        "ingredients": [
            _imp_ing("Tarwebloem", "100", is_flour=True),
            _imp_ing("Water", "54.5"),
            _imp_ing("Zout", "2"),
        ],
        "components": [
            {"child_name": "Voordeeg", "role": "voorbereiding"},
            {"child_name": "Soaker", "role": "voorbereiding"},
        ],
    }
    return recipe, {"Voordeeg": voordeeg, "Desem": desem, "Soaker": soaker}


class StructureMatchGoldenTests(TestCase):
    """De Liberté/Pain Germé-casus: hetzelfde deeg + extra soaker."""

    def setUp(self) -> None:
        self.tenant = _clean_tenant("golden")
        _seed_ingredients(self.tenant)
        _build_liberte(self.tenant)

    def test_golden_containment_hoge_score_plus_soaker(self) -> None:
        recipe, children = _pain_germe_import()
        matches = find_structure_matches(self.tenant, recipe, children)

        self.assertTrue(matches, "geen structuur-match gevonden voor Pain Germé")
        top = matches[0]
        self.assertEqual(top.recipe_name, "Liberté")
        self.assertGreaterEqual(top.score, SHOW_THRESHOLD)
        # Alle drie de bestaande lagen herkend.
        self.assertEqual(len(top.diff.matched_layers), 3)
        # De soaker is de "+ extra".
        self.assertIn("Soaker", top.diff.extra_components)
        # De afwijkende hoofddeeg-water (54,5 vs 53,0) staat in de diff.
        water_dev = [
            d for d in top.diff.deviations if d.ingredient == "water" and d.layer == "Liberté"
        ]
        self.assertEqual(len(water_dev), 1)
        self.assertAlmostEqual(water_dev[0].import_pp, 54.5, places=1)
        self.assertAlmostEqual(water_dev[0].existing_pp, 53.0, places=1)

    def test_identiek_recept_scoort_hoger_dan_afwijkend(self) -> None:
        """Een import met exact hoofddeeg-water 53 scoort hoger dan 54,5 (strakheid)."""
        recipe, children = _pain_germe_import()
        afwijkend = find_structure_matches(self.tenant, recipe, children)[0].score

        recipe["ingredients"][1] = _imp_ing("Water", "53")  # exact gelijk aan Liberté
        identiek = find_structure_matches(self.tenant, recipe, children)[0].score
        self.assertGreater(identiek, afwijkend)

    def test_ander_recept_geen_match(self) -> None:
        """Een totaal ander recept (geen gedeeld voordeeg) levert geen containment-match."""
        recipe = {
            "name": "Krentenbol",
            "ingredients": [_imp_ing("Tarwebloem", "100", is_flour=True), _imp_ing("Water", "60")],
            "components": [],
        }
        self.assertEqual(find_structure_matches(self.tenant, recipe, {}), [])

    def test_leeg_recept_geen_crash(self) -> None:
        recipe = {"name": "Leeg", "ingredients": [], "components": []}
        self.assertEqual(find_structure_matches(self.tenant, recipe, {}), [])


class DoughTakeoverContractTests(TestCase):
    """`dough_links` levert het volle "neem deeg over"-contract: de hoofddeeg-root als
    basisdeeg-target, de gedekte sublagen apart, en de echte extra's apart - zodat de
    review/confirm-laag straks een basisdeeg-koppeling kan maken zonder dubbel deeg."""

    def setUp(self) -> None:
        self.tenant = _clean_tenant("takeover")
        _seed_ingredients(self.tenant)
        self.liberte = _build_liberte(self.tenant)

    def _liberte_tree(self) -> Any:
        return tree_by_recipe_id(existing_trees_for_tenant(self.tenant), self.liberte.id)

    def test_containment_levert_root_target_covered_subs_en_extras(self) -> None:
        recipe, children = _pain_germe_import()
        takeover = dough_links(recipe, children, self._liberte_tree())

        # De hoofddeeg-root is de basisdeeg-target (precies de match die de oude
        # `dough_links` weggooide).
        self.assertEqual(takeover.basisdeeg_target, self.liberte.id)
        # De gedeelde sublagen (voordeeg -> desem) zitten in covered_subs; de root NIET.
        self.assertIn(normalize_name("Voordeeg"), takeover.covered_subs)
        self.assertIn(normalize_name("Desem"), takeover.covered_subs)
        self.assertNotIn(normalize_name("Pain Germé"), takeover.covered_subs)
        # De Soaker is de echte extra (gescheiden van de gedekte sublagen).
        self.assertIn("Soaker", takeover.extras)
        self.assertNotIn("Voordeeg", takeover.extras)
        self.assertNotIn("Desem", takeover.extras)

    def test_geen_containment_geeft_geen_basisdeeg_target(self) -> None:
        """Een ander recept (geen gedeeld voordeeg) -> geen containment -> fail-closed:
        geen target, geen covered_subs, geen extras."""
        recipe = {
            "name": "Krentenbol",
            "ingredients": [_imp_ing("Tarwebloem", "100", is_flour=True), _imp_ing("Water", "60")],
            "components": [],
        }
        takeover = dough_links(recipe, {}, self._liberte_tree())

        self.assertIsNone(takeover.basisdeeg_target)
        self.assertEqual(takeover.covered_subs, {})
        self.assertEqual(takeover.extras, ())


class DoughTakeoverTenantIsolationTests(TestCase):
    """Misbruik: een recept van een andere tenant mag nooit als basisdeeg-target dienen.
    De bomen zijn tenant-gescopt opgehaald, dus een vreemd recept-id valt buiten de
    bomen (tree_by_recipe_id -> None) en `dough_links` wordt nooit met dat deeg gevoed."""

    def setUp(self) -> None:
        self.tenant_a = _clean_tenant("takeover-a")
        self.tenant_b = _clean_tenant("takeover-b")
        _seed_ingredients(self.tenant_b)
        self.liberte_b = _build_liberte(self.tenant_b)  # alleen B heeft Liberté

    def test_cross_tenant_target_buiten_de_bomen(self) -> None:
        # Tenant A's bomen bevatten B's Liberté NIET -> geen target beschikbaar.
        self.assertIsNone(
            tree_by_recipe_id(existing_trees_for_tenant(self.tenant_a), self.liberte_b.id)
        )
        # Controle: binnen B's eigen bomen is hetzelfde id wél te vinden.
        self.assertIsNotNone(
            tree_by_recipe_id(existing_trees_for_tenant(self.tenant_b), self.liberte_b.id)
        )


class StructureMatchTenantIsolationTests(TestCase):
    """Misbruik: de match kijkt nooit naar recepten van een andere tenant."""

    def setUp(self) -> None:
        self.tenant_a = _clean_tenant("iso-a")
        self.tenant_b = _clean_tenant("iso-b")
        _seed_ingredients(self.tenant_b)
        _build_liberte(self.tenant_b)  # alleen B heeft Liberté

    def test_match_alleen_binnen_eigen_tenant(self) -> None:
        recipe, children = _pain_germe_import()
        # Positieve controle: tegen B (heeft Liberté) -> match.
        self.assertTrue(find_structure_matches(self.tenant_b, recipe, children))
        # Isolatie: tegen A (leeg) -> geen match, ook al heeft B een treffer.
        self.assertEqual(find_structure_matches(self.tenant_a, recipe, children), [])
