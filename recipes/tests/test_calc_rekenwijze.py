"""De rekenmotor leest de rekenwijze van een deeg (ADR-0027)."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.engine import calculate_components
from recipes.services.calc.errors import CalculationError
from recipes.services.calc.types import ComponentPayload, IngredientPayload, RecipePayload

D = Decimal


def ing(naam: str, pct: str | None, gram: str | None, meel: bool = False) -> IngredientPayload:
    return IngredientPayload(
        ingredient_id=abs(hash(naam)) % 10_000,
        name=naam,
        percentage=D(pct) if pct else None,
        amount_grams=D(gram) if gram else None,
        is_flour=meel,
        category="bloem" if meel else "overig",
        allergens=(),
        allergen_free=False,
    )


def recept(
    regels: tuple[IngredientPayload, ...],
    koppels: tuple[ComponentPayload, ...] = (),
    rekenwijze: str = "",
) -> RecipePayload:
    return RecipePayload(
        recipe_id=1,
        recipe_name="Test",
        tenant_slug="t",
        quantity=1,
        piece_weight=D("1000"),
        production_loss=D("0"),
        bake_loss=D("0"),
        ingredients=regels,
        components=koppels,
        doel_deeg=D("1000"),
        rekenwijze=rekenwijze,
    )


def grammen(payload: RecipePayload) -> dict[str, Decimal]:
    return {
        i.ingredient_name: i.grams for c in calculate_components(payload) for i in c.ingredients
    }


# Percentages en grammen spreken elkaar hier bewust tegen: 100/60 tegenover 500/500.
TEGENSTRIJDIG = (ing("Bloem", "100", "500", True), ing("Water", "60", "500"))


class MotorLeestRekenwijzeTests(SimpleTestCase):
    def test_leeg_rekent_zoals_altijd_op_de_percentages(self) -> None:
        self.assertEqual(
            grammen(recept(TEGENSTRIJDIG)), {"Bloem": D("625.00"), "Water": D("375.00")}
        )

    def test_pct_rekent_op_de_percentages(self) -> None:
        self.assertEqual(
            grammen(recept(TEGENSTRIJDIG, rekenwijze="pct")),
            {"Bloem": D("625.00"), "Water": D("375.00")},
        )

    def test_gram_rekent_naar_verhouding_van_de_gewichten(self) -> None:
        self.assertEqual(
            grammen(recept(TEGENSTRIJDIG, rekenwijze="gram")),
            {"Bloem": D("500.00"), "Water": D("500.00")},
        )

    def test_gram_met_een_regel_zonder_gewicht_is_een_fout(self) -> None:
        # R7a: de motor raadt niet meer; payload_io leidt de rekenwijze af als de rijen er niet
        # bij passen (test_motor_strikt), de motor zelf weigert.
        regels = (ing("Bloem", "100", "500", True), ing("Water", "60", None))
        with self.assertRaises(CalculationError):
            calculate_components(recept(regels, rekenwijze="gram"))

    def test_rekenwijze_van_een_subrecept_geldt_voor_dat_subrecept(self) -> None:
        def soaker(rekenwijze: str) -> ComponentPayload:
            return ComponentPayload(
                recipe_id=2,
                recipe_name="Soaker",
                role="voorbereiding",
                percentage=D("50"),
                amount_grams=None,
                prep_time_hours=None,
                ingredients=(ing("Zaden", "100", "300"), ing("Weekwater", "100", "100")),
                children=(),
                rekenwijze=rekenwijze,
            )

        deeg = (ing("Bloem", "100", None, True), ing("Water", "50", None))
        leeg = grammen(recept(deeg, (soaker(""),), rekenwijze="pct"))
        vast = grammen(recept(deeg, (soaker("gram"),), rekenwijze="pct"))
        self.assertEqual((leeg["Zaden"], leeg["Weekwater"]), (D("125.00"), D("125.00")))
        self.assertEqual((vast["Zaden"], vast["Weekwater"]), (D("187.50"), D("62.50")))
        self.assertEqual(leeg["Bloem"], vast["Bloem"])
