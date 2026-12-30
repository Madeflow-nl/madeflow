"""Onzichtbare afnemers via ``bereken`` (COMMIT_R8a1): elke uitvoer is gelijk aan die van de oude
aanroep (in de test nagebouwd), voor alle harnasvormen, internetrecepten en K-vormen.

Rekenendpoint (met en zonder stuksgewicht, 1 en 7 stuks), hydratatie en declaratie van het
overzicht, de geneste weergave, en voeding en declaratie van de productsync. Alleen verzonnen
recepten.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe
from recipes.services.calc.bereken import heeft_batch, standaardbatch_g
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.calc.verlies import verliesfactor
from recipes.services.recipe_calc import (
    CalculationResult,
    calculate,
    generate_ingredient_declaration,
    generate_ingredient_declaration_from_percentages,
    nested_compositions_for_display,
    resolve_recipe_loss,
)
from recipes.services.sync_products import _build_ingredients_text, _build_nutrition
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen
from recipes.views.recipe_calculate import _serialize_calculation_result
from recipes.views.recipe_read import _hydration_and_declaration

D0 = Decimal("0")


def oud_per_stuk(recept: Recipe, stuks: int) -> CalculationResult:
    """*stuks* stuks van de batch (nagebouwd): batch / verlies / aantal per stuk (R16f; vóór R16f
    het stuksgewicht van het recept, dat bij de harnasvormen niet bij de batch past)."""
    batch = standaardbatch_g(recept)
    if batch is None:
        raise ValueError("geen batch")
    productie, bak = resolve_recipe_loss(recept)
    stuk = (batch / verliesfactor(productie, bak) / (recept.default_quantity or 1)).quantize(
        Decimal("0.000001")
    )
    return calculate(recept, stuks, stuk, productie, bak)


def oud_proef(recept: Recipe) -> CalculationResult:
    """Zoals de vaste 1000 g zonder verlies vóór R8a1."""
    return calculate(recept, 1, Decimal("1000"), D0, D0)


def als_json(data: Any) -> Any:
    return json.loads(json.dumps(data, default=str))


@override_settings(RATELIMIT_ENABLE=False)
class AfnemersViaBerekenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recepten = {
            **bouw_vormen(self.tenant),
            **bouw_internet(self.tenant),
            **bouw_k_vormen(self.tenant),
        }
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)

    def _alle(self) -> list[tuple[str, Recipe]]:
        return [(r.name, r) for r in Recipe.objects.filter(tenant=self.tenant).order_by("pk")]

    def test_rekenendpoint_met_en_zonder_stuksgewicht(self) -> None:
        for naam, recept in self._alle():
            for stuks in (1, 7):
                with self.subTest(recept=naam, stuks=stuks):
                    url = reverse("recipes:api_recipe_calculate_by_id", args=[recept.pk])
                    antwoord = self.client.get(url, {"quantity": stuks})
                    # R16g: de poort is de batch, niet het stuksgewicht van het recept.
                    if heeft_batch(recept):
                        try:
                            oud = oud_per_stuk(recept, stuks)
                        except ValueError:
                            self.assertEqual(antwoord.status_code, 400)
                            continue
                    else:
                        oud = oud_proef(recept)
                    verwacht = {
                        **_serialize_calculation_result(oud),
                        "scaled": heeft_batch(recept),
                    }
                    self.assertEqual(antwoord.status_code, 200)
                    self.assertEqual(antwoord.json(), als_json(verwacht))

    def test_rekenendpoint_weigert_andere_bakkerij_en_ongeldig_aantal(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")
        url = reverse("recipes:api_recipe_calculate_by_id", args=[vreemd.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        eigen = self.recepten["01_pct"]
        url = reverse("recipes:api_recipe_calculate_by_id", args=[eigen.pk])
        for fout in ("0", "-3", "abc"):
            self.assertEqual(self.client.get(url, {"quantity": fout}).status_code, 400)

    def test_hydratatie_en_declaratie_van_het_overzicht(self) -> None:
        for naam, recept in self._alle():
            with self.subTest(recept=naam):
                try:
                    oud = oud_proef(recept)
                except ValueError:
                    self.assertEqual(_hydration_and_declaration(recept), ({}, None))
                    continue
                hydratatie, declaratie = _hydration_and_declaration(recept)
                self.assertEqual(
                    hydratatie["total_hydration"],
                    float(oud.total_hydration) if oud.total_hydration is not None else None,
                )
                self.assertEqual(
                    [c["hydration"] for c in hydratatie["component_hydration"]],
                    [
                        float(c.hydration) if c.hydration is not None else None
                        for c in oud.components
                    ],
                )
                verwacht = (
                    generate_ingredient_declaration(recept, oud) if heeft_batch(recept) else None
                )
                self.assertEqual(declaratie, verwacht)

    def test_geneste_weergave_en_productsync(self) -> None:
        for naam, recept in self._alle():
            with self.subTest(recept=naam):
                try:
                    oud = oud_per_stuk(recept, 1) if heeft_batch(recept) else None
                except ValueError:
                    oud = None
                self._geneste_weergave(recept, oud)
                # R16a: zonder stuksgewicht rusten declaratie en voeding op de batch (tot R16a:
                # declaratie op procenten en geen voeding).
                self._productsync(recept, oud if oud is not None else _batch_of_niets(recept))

    def _geneste_weergave(self, recept: Recipe, oud: CalculationResult | None) -> None:
        if oud is None:
            return
        per_regel = {
            (c.parent_recipe_id, c.recipe_id, i.regel_id): float(i.grams)
            for c in oud.components
            for i in c.ingredients
            if i.regel_id is not None
        }
        for info in nested_compositions_for_display(recept):
            for regel in info.ingredients:
                sleutel = (info.parent_recipe_id, info.recipe_id, regel["regel_id"])
                if sleutel in per_regel:
                    self.assertEqual(regel["amount_grams"], per_regel[sleutel])

    def _productsync(self, recept: Recipe, oud: CalculationResult | None) -> None:
        tekst = generate_ingredient_declaration(recept, oud) if oud is not None else ""
        if not tekst:
            tekst = generate_ingredient_declaration_from_percentages(recept)
        from django.utils.html import strip_tags

        self.assertEqual(_build_ingredients_text(recept), strip_tags(tekst))
        voeding = _build_nutrition(recept)
        n = oud.nutrition_per_100g if oud is not None else None
        if n is None or not n.is_complete:
            self.assertIsNone(voeding)
        else:
            assert voeding is not None
            self.assertEqual(voeding["energy_kj"], n.energy_kj)
            self.assertEqual(voeding["salt"], n.salt)


def _batch_of_niets(recept: Recipe) -> CalculationResult | None:
    from recipes.services.calc.bereken import GeenBatch, Standaardbatch, bereken

    try:
        return bereken(recept, Standaardbatch())
    except (GeenBatch, ValueError):
        return None
