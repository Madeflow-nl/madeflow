"""Engine-vangnet (C3): log een gram-only-onderdeel/ingredient in pct-modus.

Na C1 (save-laag) + C2 (backfill) zou een gram-only item in pct-modus zeldzaam
moeten zijn (bloem-loos recept dat niet afleidbaar was, of onverwachte data). Dit
vangnet maakt die resterende staat NIET-stil: `compute_full_result` logt een
gestructureerde waarschuwing. Pakket 1: er wordt NIET herrekend - de berekende
grammen blijven exact gelijk (dat bewijzen golden + parity).

Deze tests gebruiken direct-geconstrueerde payloads (geen DB): logt bij een
gemengde staat, zwijgt bij een schoon recept en bij een (niet-buggy) puur-gram
recept. Zie docs/plans/PLAN_RECEPT_CALC_PCT_GRAM_FIX.md (C3).
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.types import (
    ComponentPayload,
    IngredientPayload,
    RecipePayload,
)

_LOGGER = "recipes.services.calc.integrations"
_EVENT = "recipe_calc_gram_only_in_pct"


def _ing(
    name: str,
    *,
    pct: Decimal | None = None,
    grams: Decimal | None = None,
    is_flour: bool = False,
    iid: int = 1,
) -> IngredientPayload:
    return IngredientPayload(
        ingredient_id=iid,
        name=name,
        percentage=pct,
        amount_grams=grams,
        is_flour=is_flour,
        category="bloem" if is_flour else "overig",
        allergens=(),
        allergen_free=True,
    )


def _comp(
    name: str,
    *,
    pct: Decimal | None = None,
    grams: Decimal | None = None,
    ings: tuple[IngredientPayload, ...] = (),
    role: str = "voorbereiding",
    rid: int = 100,
) -> ComponentPayload:
    return ComponentPayload(
        recipe_id=rid,
        recipe_name=name,
        role=role,
        percentage=pct,
        amount_grams=grams,
        prep_time_hours=None,
        ingredients=ings,
        children=(),
    )


def _payload(
    *,
    ingredients: tuple[IngredientPayload, ...] = (),
    components: tuple[ComponentPayload, ...] = (),
) -> RecipePayload:
    return RecipePayload(
        recipe_id=1,
        recipe_name="VG Test",
        tenant_slug="t",
        quantity=1,
        piece_weight=Decimal("1000"),
        production_loss=Decimal("0"),
        bake_loss=Decimal("0"),
        ingredients=ingredients,
        components=components,
    )


class GramOnlyInPctVangnetTests(SimpleTestCase):
    def test_gram_only_onderdeel_in_pct_root_wordt_gelogd(self) -> None:
        """Pct-root (bloem 100% + water 60%) met een gram-only onderdeel -> warning."""
        payload = _payload(
            ingredients=(
                _ing("Bloem", pct=Decimal("100"), is_flour=True, iid=1),
                _ing("Water", pct=Decimal("60"), iid=2),
            ),
            components=(
                _comp(
                    "Soaker",
                    pct=None,
                    grams=Decimal("500"),
                    ings=(_ing("Zaad", grams=Decimal("500"), iid=3),),
                    rid=100,
                ),
            ),
        )
        with self.assertLogs(_LOGGER, level="WARNING") as cm:
            result = compute_full_result(payload)

        self.assertTrue(
            any(_EVENT in line for line in cm.output),
            f"verwacht een {_EVENT}-waarschuwing, kreeg: {cm.output}",
        )
        # Geen herrekening: het deeggewicht blijft gewoon target (1 * 1000 * 1.0).
        self.assertEqual(result.total_dough_weight, Decimal("1000.00"))

    def test_gram_only_ingredient_in_pct_root_wordt_gelogd(self) -> None:
        """Pct-root met een gram-only ingredient (zout) -> warning."""
        payload = _payload(
            ingredients=(
                _ing("Bloem", pct=Decimal("100"), is_flour=True, iid=1),
                _ing("Zout", pct=None, grams=Decimal("20"), iid=2),
            ),
        )
        with self.assertLogs(_LOGGER, level="WARNING") as cm:
            compute_full_result(payload)
        self.assertTrue(any(_EVENT in line for line in cm.output))

    def test_schoon_recept_geeft_geen_signaal(self) -> None:
        """Alle percentages aanwezig -> geen waarschuwing (geen vals alarm)."""
        payload = _payload(
            ingredients=(
                _ing("Bloem", pct=Decimal("100"), is_flour=True, iid=1),
                _ing("Water", pct=Decimal("60"), iid=2),
            ),
            components=(
                _comp(
                    "Soaker",
                    pct=Decimal("50"),
                    grams=None,
                    ings=(_ing("Zaad", pct=Decimal("100"), is_flour=True, iid=3),),
                    rid=100,
                ),
            ),
        )
        with self.assertNoLogs(_LOGGER, level="WARNING"):
            compute_full_result(payload)

    def test_puur_gram_recept_geeft_geen_signaal(self) -> None:
        """Puur-gram (total_pct=0, niet buggy: gram-proportioneel) -> geen alarm."""
        payload = _payload(
            ingredients=(_ing("Bloem", pct=None, grams=Decimal("1000"), is_flour=True, iid=1),),
            components=(
                _comp(
                    "Soaker",
                    pct=None,
                    grams=Decimal("500"),
                    ings=(_ing("Zaad", grams=Decimal("500"), iid=3),),
                    rid=100,
                ),
            ),
        )
        with self.assertNoLogs(_LOGGER, level="WARNING"):
            compute_full_result(payload)
