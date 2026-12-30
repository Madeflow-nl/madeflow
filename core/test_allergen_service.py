"""Tests for allergen hint-check service."""

from __future__ import annotations

from django.test import TestCase

from core.allergen_service import (
    AllergenHint,
    check_allergen_hints,
    normalize_allergens,
    suggest_allergens_for_name,
)


class CheckAllergenHintsTest(TestCase):
    """Tests for check_allergen_hints."""

    def test_missing_gluten_from_spelt(self) -> None:
        """Spelt in ingredients but gluten not selected."""
        hints = check_allergen_hints("speltmeel, water, zout", [])
        missing = [h for h in hints if h.direction == "missing"]
        codes = [h.code for h in missing]
        self.assertIn("gluten", codes)

    def test_eigen_tekst_is_geen_ei(self) -> None:
        """ "ei" zit ook in "eigen": een kort zoekwoord telt alleen als heel woord (10 dec 2026)."""
        codes = [h.code for h in check_allergen_hints("eigen tekst, water", [])]
        self.assertNotIn("eggs", codes)
        for tekst in ("meel, ei, zout", "meel (ei)", "eieren, suiker", "eigeel"):
            gemist = [h.code for h in check_allergen_hints(tekst, []) if h.direction == "missing"]
            self.assertIn("eggs", gemist, tekst)

    def test_missing_milk_from_boter(self) -> None:
        """Boter in ingredients but milk not selected."""
        hints = check_allergen_hints("tarwebloem, boter, suiker", ["gluten"])
        missing = [h for h in hints if h.direction == "missing"]
        codes = [h.code for h in missing]
        self.assertIn("milk", codes)

    def test_no_false_positive_water(self) -> None:
        """Water should not trigger any allergen hint."""
        hints = check_allergen_hints("water, zout", [])
        missing = [h for h in hints if h.direction == "missing"]
        self.assertEqual(len(missing), 0)

    def test_extra_allergen_selected_but_not_in_text(self) -> None:
        """Allergen selected but not found in text."""
        hints = check_allergen_hints("water, zout", ["nuts"])
        extra = [h for h in hints if h.direction == "extra"]
        codes = [h.code for h in extra]
        self.assertIn("nuts", codes)

    def test_empty_ingredients_text(self) -> None:
        """Empty text returns no hints."""
        hints = check_allergen_hints("", ["gluten", "milk"])
        self.assertEqual(hints, [])

    def test_empty_allergens_list(self) -> None:
        """Empty allergens with text containing allergens returns missing hints."""
        hints = check_allergen_hints("tarwebloem, boter", [])
        missing = [h for h in hints if h.direction == "missing"]
        self.assertGreater(len(missing), 0)

    def test_case_insensitive(self) -> None:
        """Matching is case-insensitive."""
        hints = check_allergen_hints("SPELTMEEL, Boter", [])
        missing = [h for h in hints if h.direction == "missing"]
        codes = [h.code for h in missing]
        self.assertIn("gluten", codes)
        self.assertIn("milk", codes)

    def test_multiple_matches(self) -> None:
        """Multiple allergens detected at once."""
        hints = check_allergen_hints("speltbloem, boter, eieren, sesamzaad", [])
        missing = [h for h in hints if h.direction == "missing"]
        codes = [h.code for h in missing]
        self.assertIn("gluten", codes)
        self.assertIn("milk", codes)
        self.assertIn("eggs", codes)
        self.assertIn("sesame", codes)

    def test_no_hints_when_all_correct(self) -> None:
        """No hints when allergens match text perfectly."""
        hints = check_allergen_hints("speltmeel, boter", ["gluten", "milk"])
        self.assertEqual(len(hints), 0)

    def test_returns_named_tuples(self) -> None:
        """Hints are AllergenHint NamedTuples."""
        hints = check_allergen_hints("speltmeel", [])
        self.assertGreater(len(hints), 0)
        hint = hints[0]
        self.assertIsInstance(hint, AllergenHint)
        self.assertTrue(hasattr(hint, "code"))
        self.assertTrue(hasattr(hint, "label"))
        self.assertTrue(hasattr(hint, "direction"))
        self.assertTrue(hasattr(hint, "hint"))

    def test_hint_message_contains_matched_term(self) -> None:
        """Missing hint message mentions the matched term."""
        hints = check_allergen_hints("tahini", [])
        missing = [h for h in hints if h.code == "sesame"]
        self.assertEqual(len(missing), 1)
        self.assertIn("tahini", missing[0].hint)


class SuggestAllergensForNameTest(TestCase):
    """Tests for suggest_allergens_for_name."""

    def test_tarwebloem_suggests_gluten(self) -> None:
        """Tarwebloem should suggest gluten (matched on 'tarwe')."""
        result = suggest_allergens_for_name("Tarwebloem")
        codes = [r["code"] for r in result]
        self.assertIn("gluten", codes)
        gluten = next(r for r in result if r["code"] == "gluten")
        self.assertEqual(gluten["matched_term"], "tarwe")

    def test_boter_suggests_milk(self) -> None:
        """Boter should suggest milk."""
        result = suggest_allergens_for_name("Boter")
        codes = [r["code"] for r in result]
        self.assertIn("milk", codes)
        milk = next(r for r in result if r["code"] == "milk")
        self.assertEqual(milk["matched_term"], "boter")

    def test_amandelmeel_suggests_nuts_and_gluten(self) -> None:
        """Amandelmeel should suggest both nuts (amandel) and gluten (meel)."""
        result = suggest_allergens_for_name("Amandelmeel")
        codes = [r["code"] for r in result]
        self.assertIn("nuts", codes)
        self.assertIn("gluten", codes)

    def test_zout_suggests_nothing(self) -> None:
        """Zout should not trigger any allergen suggestion."""
        result = suggest_allergens_for_name("Zout")
        self.assertEqual(result, [])

    def test_water_suggests_nothing(self) -> None:
        """Water should not trigger any allergen suggestion."""
        result = suggest_allergens_for_name("Water")
        self.assertEqual(result, [])

    def test_eieren_suggests_eggs(self) -> None:
        """Eieren should suggest eggs."""
        result = suggest_allergens_for_name("Eieren")
        codes = [r["code"] for r in result]
        self.assertIn("eggs", codes)

    def test_case_insensitive(self) -> None:
        """Matching is case-insensitive."""
        result = suggest_allergens_for_name("TARWEBLOEM")
        codes = [r["code"] for r in result]
        self.assertIn("gluten", codes)

    def test_sesamzaad_suggests_sesame(self) -> None:
        """Sesamzaad should suggest sesame."""
        result = suggest_allergens_for_name("Sesamzaad")
        codes = [r["code"] for r in result]
        self.assertIn("sesame", codes)

    def test_result_has_label(self) -> None:
        """Each result should have a label field."""
        result = suggest_allergens_for_name("Boter")
        self.assertGreater(len(result), 0)
        self.assertIn("label", result[0])
        self.assertIn("code", result[0])
        self.assertIn("matched_term", result[0])

    def test_empty_string(self) -> None:
        """Empty string should return no suggestions."""
        result = suggest_allergens_for_name("")
        self.assertEqual(result, [])

    def test_sojameel_suggests_soy_and_gluten(self) -> None:
        """Sojameel should suggest both soy and gluten."""
        result = suggest_allergens_for_name("Sojameel")
        codes = [r["code"] for r in result]
        self.assertIn("soy", codes)
        self.assertIn("gluten", codes)


class NormalizeAllergensTest(TestCase):
    """Map vrije NL/EN allergeen-termen naar geldige EU-codes."""

    def test_single_dutch_term_maps_to_code(self) -> None:
        self.assertEqual(normalize_allergens(["tarwe"]), ["gluten"])

    def test_multiple_gluten_variants_dedup_to_one(self) -> None:
        # wheat (extra-tabel) + spelt/rogge (hints) -> 1x gluten
        self.assertEqual(normalize_allergens(["wheat", "spelt", "rogge"]), ["gluten"])

    def test_soy_dutch_and_english(self) -> None:
        # soja (hint) + soybeans (extra-tabel) -> 1x soy
        self.assertEqual(normalize_allergens(["soja", "soybeans"]), ["soy"])

    def test_sesame(self) -> None:
        self.assertEqual(normalize_allergens(["sesam"]), ["sesame"])

    def test_milk(self) -> None:
        self.assertEqual(normalize_allergens(["melk"]), ["milk"])

    def test_eggs(self) -> None:
        self.assertEqual(normalize_allergens(["ei"]), ["eggs"])

    def test_noten_via_extra_table(self) -> None:
        # "noten" staat niet in de nuts-hints, alleen via de extra-tabel
        self.assertEqual(normalize_allergens(["noten"]), ["nuts"])

    def test_legacy_subtype_label_maps_to_root(self) -> None:
        # haakjes-subtype uit de oude recipes-command -> root-code
        self.assertEqual(normalize_allergens(["gluten (tarwe)"]), ["gluten"])
        self.assertEqual(normalize_allergens(["noten (amandel)"]), ["nuts"])

    def test_legacy_subtype_labels_dedup(self) -> None:
        self.assertEqual(
            normalize_allergens(["gluten (tarwe)", "gluten (haver)", "ei"]),
            ["eggs", "gluten"],
        )

    def test_drop_unknown_true_removes_non_allergens(self) -> None:
        # kaneel/zaden zijn geen allergenen -> weg; gluten blijft
        self.assertEqual(
            normalize_allergens(["kaneel", "zaden", "gluten"], drop_unknown=True),
            ["gluten"],
        )

    def test_drop_unknown_false_keeps_unknown(self) -> None:
        # default (ingredient-gedrag): onbekende term blijft staan
        self.assertEqual(
            normalize_allergens(["kaneel", "gluten"]),
            ["gluten", "kaneel"],
        )

    def test_idempotent_valid_codes(self) -> None:
        self.assertEqual(normalize_allergens(["gluten", "milk"]), ["gluten", "milk"])

    def test_output_sorted_and_deduplicated(self) -> None:
        # tarwe+gluten beide -> gluten (dedup), output gesorteerd
        self.assertEqual(
            normalize_allergens(["melk", "tarwe", "gluten"]),
            ["gluten", "milk"],
        )

    # Misbruikscenario's

    def test_unknown_code_dropped_no_crash(self) -> None:
        self.assertEqual(normalize_allergens(["onzin-code"], drop_unknown=True), [])

    def test_empty_input(self) -> None:
        self.assertEqual(normalize_allergens([]), [])

    def test_uppercase_term_is_unknown_exact_match(self) -> None:
        # exact-match (case-sensitive): "GLUTEN" valt niet onder een code,
        # default drop_unknown=False -> blijft als onbekend staan
        self.assertEqual(normalize_allergens(["GLUTEN"]), ["GLUTEN"])
        self.assertEqual(normalize_allergens(["GLUTEN"], drop_unknown=True), [])

    def test_noten_in_meervoud_suggereren_noten(self) -> None:
        """Bakkersproef 10 dec 2026 (oranje): hazelnoten en walnoten gaven geen Noten."""
        for naam in (
            "Hazelnoot",
            "Hazelnoten",
            "Walnoot",
            "Walnoten",
            "Paranoten",
            "Pecannoten",
            "Cashewnoten",
            "Pistachenoten",
            "Macadamianoten",
            "Amandelen",
        ):
            with self.subTest(naam=naam):
                codes = [r["code"] for r in suggest_allergens_for_name(naam)]
                self.assertIn("nuts", codes)
