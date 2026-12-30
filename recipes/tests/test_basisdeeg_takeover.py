"""Tests voor het basisdeeg-takeover-helper-modul (import basisdeeg-variant, COMMIT_3).

Twee lagen:
- de pure helper `build_payload`: zet het structure_match-contract om naar de
  raw_parse-payload; fail-closed (geen target -> None);
- de review-actie `take_over_dough`: slaat naast de gedeelde sublagen (`raw["links"]`)
  nu óók de basisdeeg-target op in `raw["basisdeeg"]`, name-keyed. Fail-closed bij een
  cross-tenant/onbekend recept of onvoldoende gelijkenis (raw_parse onaangeroerd).

Verse, schone tenants (de default-tenant draagt seed-recepten).
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from recipes.models_import import RecipeImport
from recipes.services.recipe_create import create_recipe
from recipes.services.recipe_import import basisdeeg_takeover
from recipes.services.recipe_import.match import normalize_name
from recipes.services.recipe_import.review import ReviewEditError, apply_edit
from recipes.services.recipe_import.structure_match import DoughTakeover
from recipes.tests.test_recipe_import_take_over_dough import _pain_germe_raw
from recipes.tests.test_structure_match import (
    _build_liberte,
    _clean_tenant,
    _ing_g,
    _seed_ingredients,
)


class BuildPayloadTests(SimpleTestCase):
    """De pure omzetting C2-contract -> raw-payload."""

    def test_target_levert_payload(self) -> None:
        takeover = DoughTakeover(
            basisdeeg_target=42,
            covered_subs={"voordeeg": 7, "desem": 8},
            extras=("Soaker",),
        )
        payload = basisdeeg_takeover.build_payload(takeover)

        assert payload is not None
        self.assertEqual(payload["target"], 42)
        # covered = gesorteerde, genormaliseerde sub-namen (deterministisch).
        self.assertEqual(payload["covered"], ["desem", "voordeeg"])
        self.assertEqual(payload["extras"], ["Soaker"])

    def test_geen_target_levert_none(self) -> None:
        """Geen containment (geen target) -> None, fail-closed."""
        takeover = DoughTakeover(basisdeeg_target=None, covered_subs={}, extras=())
        self.assertIsNone(basisdeeg_takeover.build_payload(takeover))


class TakeOverStoresBasisdeegTests(TestCase):
    """De review-actie slaat de basisdeeg-target op in raw_parse."""

    def setUp(self) -> None:
        self.tenant = _clean_tenant("bd-takeover")
        _seed_ingredients(self.tenant)
        self.liberte = _build_liberte(self.tenant)
        self.imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=_pain_germe_raw(),
        )

    def test_take_over_dough_schrijft_basisdeeg_target(self) -> None:
        apply_edit(
            self.imp,
            {"action": "take_over_dough", "recipe_index": 0, "existing_recipe_id": self.liberte.id},
        )
        self.imp.refresh_from_db()
        basisdeeg = self.imp.raw_parse[basisdeeg_takeover.RAW_KEY]
        payload = basisdeeg[normalize_name("Pain Germé")]

        # De hoofddeeg-root is de basisdeeg-target.
        self.assertEqual(payload["target"], self.liberte.id)
        # De gedeelde sublagen staan als gedekt (confirm dropt ze in C4).
        self.assertIn(normalize_name("Voordeeg"), payload["covered"])
        self.assertIn(normalize_name("Desem"), payload["covered"])
        # De Soaker is de echte extra.
        self.assertIn("Soaker", payload["extras"])

    def test_onvoldoende_gelijkenis_geen_basisdeeg(self) -> None:
        """Een plat brood zonder gedeelde sublagen -> ReviewEditError, raw onaangeroerd
        (geen basisdeeg-sleutel, geen links)."""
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
        self.imp.refresh_from_db()
        self.assertNotIn(basisdeeg_takeover.RAW_KEY, self.imp.raw_parse)
        self.assertNotIn("links", self.imp.raw_parse)

    def test_cross_tenant_target_geweigerd(self) -> None:
        """Een recept van een andere tenant -> ReviewEditError, raw onaangeroerd."""
        other = _clean_tenant("bd-other")
        _seed_ingredients(other)
        other_liberte = _build_liberte(other)
        with self.assertRaises(ReviewEditError):
            apply_edit(
                self.imp,
                {
                    "action": "take_over_dough",
                    "recipe_index": 0,
                    "existing_recipe_id": other_liberte.id,
                },
            )
        self.imp.refresh_from_db()
        self.assertNotIn(basisdeeg_takeover.RAW_KEY, self.imp.raw_parse)
        self.assertNotIn("links", self.imp.raw_parse)
