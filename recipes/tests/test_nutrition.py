"""
Tests for Big 7 nutrition fields on Ingredient: model, auto-fill, API, changelog.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, IngredientChangeLog
from recipes.nutrition_data import NUTRITION_FIELDS, suggest_nutrition_for_name

# ---------------------------------------------------------------------------
# Model tests
# ---------------------------------------------------------------------------


class IngredientNutritionModelTests(MadeFlowTestCase):
    """Test Big 7 nutrition fields on the Ingredient model."""

    def test_nutrition_fields_nullable(self) -> None:
        """All 7 fields default to None when not set."""
        ing = Ingredient.objects.create(tenant=self.tenant, name="Leeg Ingrediënt")
        ing.refresh_from_db()
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(ing, field))

    def test_nutrition_fields_save_and_read(self) -> None:
        """Values round-trip correctly through the database."""
        ing = Ingredient.objects.create(
            tenant=self.tenant,
            name="Volledig Ingrediënt",
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        ing.refresh_from_db()
        self.assertEqual(ing.energy_kj, Decimal("1418"))
        self.assertEqual(ing.fat, Decimal("1.0"))
        self.assertEqual(ing.saturated_fat, Decimal("0.15"))
        self.assertEqual(ing.carbohydrates, Decimal("72.5"))
        self.assertEqual(ing.sugars, Decimal("0.6"))
        self.assertEqual(ing.protein, Decimal("10.5"))
        self.assertEqual(ing.salt, Decimal("0.01"))


# ---------------------------------------------------------------------------
# Auto-fill / suggest function tests
# ---------------------------------------------------------------------------


class SuggestNutritionTests(MadeFlowTestCase):
    """Test suggest_nutrition_for_name() case-insensitive lookup."""

    def test_exact_match(self) -> None:
        result = suggest_nutrition_for_name("Tarwebloem")
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["energy_kj"], Decimal("1463"))

    def test_case_insensitive_match(self) -> None:
        result = suggest_nutrition_for_name("tarwebloem")
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["energy_kj"], Decimal("1463"))

    def test_case_insensitive_upper(self) -> None:
        result = suggest_nutrition_for_name("BOTER")
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["fat"], Decimal("81.2"))

    def test_no_match_returns_none(self) -> None:
        result = suggest_nutrition_for_name("Unicorn Dust")
        self.assertIsNone(result)

    def test_whitespace_stripped(self) -> None:
        result = suggest_nutrition_for_name("  Suiker  ")
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["sugars"], Decimal("100.0"))

    def test_normalized_match_internal_space(self) -> None:
        """Spellingsvariant met spatie ('rogge meel') matcht op 'Roggemeel'."""
        spaced = suggest_nutrition_for_name("rogge meel")
        exact = suggest_nutrition_for_name("Roggemeel")
        self.assertIsNotNone(spaced)
        self.assertEqual(spaced, exact)

    def test_normalized_match_hyphen_and_case(self) -> None:
        """Streepjes en hoofdletters tellen niet mee bij de fallback-match."""
        result = suggest_nutrition_for_name("Rogge-Meel")
        self.assertIsNotNone(result)
        self.assertEqual(result, suggest_nutrition_for_name("Roggemeel"))

    def test_returns_all_seven_fields(self) -> None:
        result = suggest_nutrition_for_name("Zout")
        self.assertIsNotNone(result)
        assert result is not None
        for field in NUTRITION_FIELDS:
            self.assertIn(field, result)


class SuggestNutritionAliasTests(MadeFlowTestCase):
    """De namen zoals een bakker ze schrijft vinden dezelfde NEVO-regel."""

    def _assert_same_as(self, written: str, table_name: str) -> None:
        result = suggest_nutrition_for_name(written)
        self.assertIsNotNone(result, f"{written} vond niets")
        self.assertEqual(result, suggest_nutrition_for_name(table_name))

    def test_enkelvoud_pit_en_noot(self) -> None:
        """De -pit/-noot-regel vindt het meervoud in de tabel."""
        self._assert_same_as("walnoot", "Walnoten")
        self._assert_same_as("zonnebloempit", "Zonnebloempitten")
        self._assert_same_as("pompoenpit", "Pompoenpitten")
        self._assert_same_as("hazelnoot", "Hazelnoten")

    def test_enkelvoud_zonder_vaste_uitgang_via_alias(self) -> None:
        self._assert_same_as("amandel", "Amandelen")
        self._assert_same_as("rozijn", "Rozijnen")

    def test_varianten_van_hetzelfde_product(self) -> None:
        self._assert_same_as("wit sesamzaad", "Sesamzaad")
        self._assert_same_as("zwart sesamzaad", "Sesamzaad")
        self._assert_same_as("havervlokken", "Havermout")

    def test_gedroogd_fruit_op_korte_naam(self) -> None:
        self._assert_same_as("cranberry", "Cranberry gedroogd")
        self._assert_same_as("gedroogde vijgen", "Vijgen gedroogd")
        self._assert_same_as("abrikozen", "Abrikozen gedroogd")

    def test_benaderingen_besluit_30_aug_2026(self) -> None:
        """Bewerkte varianten die NEVO niet kent, krijgen de dichtstbijzijnde regel."""
        self._assert_same_as("gewelde rozijnen", "Rozijnen")
        self._assert_same_as("spelt (gekiemd)", "Speltmeel")
        self._assert_same_as("panela suiker", "Rietsuiker")
        self._assert_same_as("panela", "Rietsuiker")

    def test_nieuwe_tabel_entries(self) -> None:
        rietsuiker = suggest_nutrition_for_name("Rietsuiker")
        self.assertIsNotNone(rietsuiker)
        assert rietsuiker is not None
        self.assertEqual(rietsuiker["energy_kj"], Decimal("1700"))
        self.assertEqual(rietsuiker["sugars"], Decimal("99.5"))

    def test_samenstelling_matcht_niet_op_het_grondwoord(self) -> None:
        """Fout-positief is erger dan geen match: 'walnootolie' is geen walnoot."""
        self.assertIsNone(suggest_nutrition_for_name("walnootolie"))
        self.assertIsNone(suggest_nutrition_for_name("kokosnoot"))

    def test_kokosolie_blijft_kokosolie(self) -> None:
        """Kokosolie mag niet op Kokosrasp vallen."""
        self.assertNotEqual(
            suggest_nutrition_for_name("Kokosolie"),
            suggest_nutrition_for_name("Kokosrasp"),
        )

    def test_bakkersnamen_uit_de_kennisbank(self) -> None:
        """Namen die de dry-run van 30 aug 2026 nog liet liggen."""
        self._assert_same_as("Ei", "Eieren")
        self._assert_same_as("Amandelen met vel", "Amandelen")
        self._assert_same_as("Amandelschaafsel", "Amandelen")

    def test_benaderingen_op_maalvorm(self) -> None:
        """Meel, vlokken en rasp van dezelfde grondstof delen de samenstelling per 100 g."""
        self._assert_same_as("Tarwemeel", "Volkorenmeel")
        self._assert_same_as("Roggevlokken", "Roggemeel")
        self._assert_same_as("Kokos", "Kokosrasp")

    def test_kokos_varianten_vallen_niet_op_de_rasp(self) -> None:
        """Kokosolie heeft een eigen regel; kokosmelk staat niet in de tabel en blijft leeg."""
        self.assertNotEqual(
            suggest_nutrition_for_name("Kokosolie"), suggest_nutrition_for_name("Kokosrasp")
        )
        self.assertIsNone(suggest_nutrition_for_name("Kokosmelk"))

    def test_ei_varianten_houden_hun_eigen_regel(self) -> None:
        """Eiwit en eigeel mogen niet op de hele-ei-regel vallen."""
        for naam in ("Eiwit", "Eigeel"):
            self.assertNotEqual(
                suggest_nutrition_for_name(naam),
                suggest_nutrition_for_name("Eieren"),
                naam,
            )

    def test_onbekend_en_leeg_geven_none(self) -> None:
        self.assertIsNone(suggest_nutrition_for_name("Bloemen/kruiden"))
        self.assertIsNone(suggest_nutrition_for_name("   "))
        self.assertIsNone(suggest_nutrition_for_name(""))
        self.assertIsNone(suggest_nutrition_for_name("tarwemeelolie"))
        self.assertIsNone(suggest_nutrition_for_name("Roggebrood"))


# ---------------------------------------------------------------------------
# Data migration test (verify seed ingredients have nutrition)
# ---------------------------------------------------------------------------


class SeedNutritionDataTests(MadeFlowTestCase):
    """Test that the data migration populated seed ingredients."""

    def test_tarwebloem_has_nutrition(self) -> None:
        """Seeded Tarwebloem should have NEVO nutrition values."""
        ing = Ingredient.objects.filter(tenant=self.tenant, name__iexact="Tarwebloem").first()
        if ing is None:
            self.skipTest("Tarwebloem not seeded for this tenant")
        self.assertEqual(ing.energy_kj, Decimal("1463"))
        self.assertIsNotNone(ing.fat)

    def test_renamed_ingredient_not_failed(self) -> None:
        """An ingredient not in NEVO data should still have None nutrition."""
        ing = Ingredient.objects.create(tenant=self.tenant, name="Niet-bestaand ingrediënt")
        ing.refresh_from_db()
        self.assertIsNone(ing.energy_kj)


# ---------------------------------------------------------------------------
# API tests
# ---------------------------------------------------------------------------


class IngredientCreateNutritionApiTests(MadeFlowTestCase):
    """Test nutrition auto-fill on ingredient_create endpoint."""

    def _create(self, data: dict[str, Any]) -> Any:
        return self.client.post(
            reverse("recipes:api_ingredient_create"),
            json.dumps(data),
            content_type="application/json",
        )

    def test_create_auto_fills_nutrition(self) -> None:
        """Creating 'Boter' auto-fills NEVO nutrition + auto_nutrition=True."""
        resp = self._create({"name": "Roomboter"})
        self.assertEqual(resp.status_code, 201)
        data = json.loads(resp.content)
        self.assertTrue(data["auto_nutrition"])
        self.assertEqual(data["energy_kj"], "3033")
        self.assertEqual(data["fat"], "81.2")

    def test_create_unknown_name_no_autofill(self) -> None:
        """Creating unknown ingredient has auto_nutrition=False, fields None."""
        resp = self._create({"name": "Mysterie Poeder"})
        self.assertEqual(resp.status_code, 201)
        data = json.loads(resp.content)
        self.assertFalse(data["auto_nutrition"])
        self.assertIsNone(data["energy_kj"])

    def test_create_explicit_nutrition_overrides_autofill(self) -> None:
        """Explicit nutrition values take precedence over auto-fill."""
        resp = self._create(
            {
                "name": "Custom Boter",
                "energy_kj": "9999",
                "fat": "99.9",
                "saturated_fat": "50.00",
                "carbohydrates": "0.0",
                "sugars": "0.0",
                "protein": "0.0",
                "salt": "0.00",
            }
        )
        self.assertEqual(resp.status_code, 201)
        data = json.loads(resp.content)
        self.assertFalse(data["auto_nutrition"])
        self.assertEqual(data["energy_kj"], "9999")

    def test_create_nutrition_persisted(self) -> None:
        """Auto-filled nutrition values are persisted to the database."""
        self._create({"name": "Cacaopoeder"})
        ing = Ingredient.objects.get(tenant=self.tenant, name="Cacaopoeder")
        self.assertEqual(ing.energy_kj, Decimal("1567"))
        self.assertEqual(ing.fat, Decimal("21.7"))


class IngredientUpdateNutritionApiTests(MadeFlowTestCase):
    """Test nutrition update via ingredient_update_api endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Update Test Bloem",
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )

    def _update(self, data: dict[str, Any]) -> Any:
        return self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.pk]),
            json.dumps(data),
            content_type="application/json",
        )

    def test_update_nutrition_fields(self) -> None:
        """Updating nutrition fields saves and returns new values."""
        resp = self._update({"energy_kj": "2000", "fat": "5.5"})
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["energy_kj"], "2000")
        self.assertEqual(data["fat"], "5.5")
        self.ingredient.refresh_from_db()
        self.assertEqual(self.ingredient.energy_kj, Decimal("2000"))
        self.assertEqual(self.ingredient.fat, Decimal("5.5"))

    def test_update_nutrition_to_none(self) -> None:
        """Setting a nutrition field to null clears it."""
        resp = self._update({"energy_kj": None})
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertIsNone(data["energy_kj"])
        self.ingredient.refresh_from_db()
        self.assertIsNone(self.ingredient.energy_kj)


class IngredientDetailNutritionApiTests(MadeFlowTestCase):
    """Test nutrition fields in ingredient_detail_api response."""

    def test_detail_contains_nutrition_fields(self) -> None:
        """Detail response includes all 7 nutrition fields."""
        ing = Ingredient.objects.create(
            tenant=self.tenant,
            name="Detail Nutrition Bloem",
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        resp = self.client.get(reverse("recipes:api_ingredient_detail", args=[ing.pk]))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["energy_kj"], "1418")
        self.assertEqual(data["fat"], "1.0")
        self.assertEqual(data["saturated_fat"], "0.15")
        self.assertEqual(data["salt"], "0.01")

    def test_detail_nutrition_null_when_empty(self) -> None:
        """Detail response returns None for unfilled nutrition fields."""
        ing = Ingredient.objects.create(tenant=self.tenant, name="Detail Leeg Ingrediënt")
        resp = self.client.get(reverse("recipes:api_ingredient_detail", args=[ing.pk]))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        for field in NUTRITION_FIELDS:
            self.assertIsNone(data[field])


# ---------------------------------------------------------------------------
# ChangeLog tests
# ---------------------------------------------------------------------------


class NutritionChangeLogTests(MadeFlowTestCase):
    """Test that nutrition updates create correct changelog entries."""

    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Changelog Nutrition Bloem",
            energy_kj=Decimal("1000"),
            fat=Decimal("2.0"),
            saturated_fat=Decimal("0.50"),
            carbohydrates=Decimal("70.0"),
            sugars=Decimal("1.0"),
            protein=Decimal("10.0"),
            salt=Decimal("0.50"),
        )

    def _update(self, data: dict[str, Any]) -> Any:
        return self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.pk]),
            json.dumps(data),
            content_type="application/json",
        )

    def test_nutrition_change_logged_as_group(self) -> None:
        """Nutrition change creates a single 'nutrition' entry in changelog."""
        resp = self._update({"energy_kj": "2000", "fat": "5.0"})
        self.assertEqual(resp.status_code, 200)
        entry = IngredientChangeLog.objects.get(ingredient=self.ingredient)
        self.assertEqual(entry.action, "updated")
        self.assertIn("nutrition", entry.changes)
        self.assertEqual(entry.changes["nutrition"]["old"]["energy_kj"], "1000")
        self.assertEqual(entry.changes["nutrition"]["new"]["energy_kj"], "2000")
        self.assertEqual(entry.changes["nutrition"]["old"]["fat"], "2.0")
        self.assertEqual(entry.changes["nutrition"]["new"]["fat"], "5.0")

    def test_no_changelog_when_nutrition_unchanged(self) -> None:
        """No changelog entry when nutrition values don't change."""
        resp = self._update({"energy_kj": "1000"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(IngredientChangeLog.objects.count(), 0)
