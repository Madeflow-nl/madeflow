"""Serializer-tests voor de recepten-import (verplicht in dezelfde commit).

`RecipeImportUploadSerializer`: bestand-type + grootte + tenant-bestaat, en dat
`create()` kind afleidt en status op uploaded zet. `ReviewEditSerializer`: de
per-actie cross-field-validatie (verplichte velden, percentage>0, lege naam).
"""

from __future__ import annotations

import tempfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from core.test_base import MadeFlowTestCase, alleen_linux_xlsx
from core.tests_upload_fixtures import upload_xlsx
from recipes.serializers.recipe_import import (
    ConfirmConventionSerializer,
    ConfirmImportSerializer,
    RecipeImportLinkProductSerializer,
    RecipeImportUploadSerializer,
    ReviewEditSerializer,
)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RecipeImportUploadSerializerTests(MadeFlowTestCase):
    def _xlsx(self) -> SimpleUploadedFile:
        return upload_xlsx("recept.xlsx")

    @alleen_linux_xlsx
    def test_geldig_excel_en_tenant(self) -> None:
        serializer = RecipeImportUploadSerializer(
            data={"source_file": self._xlsx(), "tenant_id": self.tenant.pk}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_weigert_onbekende_extensie(self) -> None:
        serializer = RecipeImportUploadSerializer(
            data={
                "source_file": SimpleUploadedFile("recept.txt", b"x"),
                "tenant_id": self.tenant.pk,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("source_file", serializer.errors)

    def test_weigert_onbekende_tenant(self) -> None:
        serializer = RecipeImportUploadSerializer(
            data={"source_file": self._xlsx(), "tenant_id": 999999}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("tenant_id", serializer.errors)

    @mock.patch("recipes.serializers.recipe_import.MAX_UPLOAD_BYTES", 3)
    def test_weigert_te_groot(self) -> None:
        serializer = RecipeImportUploadSerializer(
            data={"source_file": self._xlsx(), "tenant_id": self.tenant.pk}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("source_file", serializer.errors)

    @alleen_linux_xlsx
    def test_create_leidt_kind_af_en_zet_status_uploaded(self) -> None:
        serializer = RecipeImportUploadSerializer(
            data={"source_file": self._xlsx(), "tenant_id": self.tenant.pk}
        )
        serializer.is_valid(raise_exception=True)
        recipe_import = serializer.save(created_by=self.user)

        self.assertEqual(recipe_import.kind, "excel")
        self.assertEqual(recipe_import.status, "uploaded")
        self.assertEqual(recipe_import.tenant, self.tenant)
        self.assertEqual(recipe_import.created_by, self.user)


class ReviewEditSerializerTests(SimpleTestCase):
    def test_set_opbrengst_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "set_opbrengst", "recipe_index": 0, "batch_yield": 42}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_set_opbrengst_zonder_batch_yield_geldig_leegmaken(self) -> None:
        """Leegmaken: batch_yield afwezig (of null) is een geldige bewerking."""
        serializer = ReviewEditSerializer(data={"action": "set_opbrengst", "recipe_index": 0})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_set_opbrengst_nul_of_negatief_geweigerd(self) -> None:
        """Misbruikscenario COMMIT_7: 0/negatief krijgt een nette 400 aan de voordeur."""
        for waarde in (0, -3):
            serializer = ReviewEditSerializer(
                data={"action": "set_opbrengst", "recipe_index": 0, "batch_yield": waarde}
            )
            self.assertFalse(serializer.is_valid(), f"batch_yield={waarde} had moeten weigeren")
            self.assertIn("batch_yield", str(serializer.errors))

    def test_set_opbrengst_zonder_recipe_index_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(data={"action": "set_opbrengst", "batch_yield": 42})
        self.assertFalse(serializer.is_valid())
        self.assertIn("recipe_index", str(serializer.errors))

    def test_geldige_ingredient_edit(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "percentage": 40,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_geldige_component_ingredient_edit(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_component_ingredient",
                "component_name": "Voordeeg",
                "ingredient_index": 0,
                "ingredient_name": "Roggemeel",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_component_ingredient_zonder_component_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_component_ingredient",
                "ingredient_index": 0,
                "ingredient_name": "Roggemeel",
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("component_name", str(serializer.errors))

    def test_component_ingredient_zonder_wijzigveld_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_component_ingredient",
                "component_name": "Voordeeg",
                "ingredient_index": 0,
            }
        )
        self.assertFalse(serializer.is_valid())

    def test_geldige_mark_component_soak(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "mark_component_soak",
                "component_name": "Voordeeg",
                "ingredient_index": 1,
                "is_soak": True,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_geldige_delete_component_ingredients(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "delete_component_ingredients",
                "component_name": "Voordeeg",
                "ingredient_indices": [0, 1],
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_geldige_delete_child(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "delete_child", "child_name": "Rogge desem"}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_delete_child_zonder_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(data={"action": "delete_child"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("child_name", str(serializer.errors))

    def test_geldige_take_over_dough(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "take_over_dough", "recipe_index": 0, "existing_recipe_id": 7}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_take_over_dough_zonder_bron_recept_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(data={"action": "take_over_dough", "recipe_index": 0})
        self.assertFalse(serializer.is_valid())
        self.assertIn("existing_recipe_id", str(serializer.errors))

    def test_geldige_group_component_to_subrecipe(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "group_component_to_subrecipe",
                "component_name": "Voordeeg",
                "ingredient_indices": [0],
                "new_component_name": "Zuurdesem",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_group_component_zonder_nieuwe_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "group_component_to_subrecipe",
                "component_name": "Voordeeg",
                "ingredient_indices": [0],
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("new_component_name", str(serializer.errors))

    def test_percentage_kleiner_gelijk_nul_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 0,
                "percentage": 0,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("percentage", serializer.errors)

    def test_lege_ingredient_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 0,
                "ingredient_name": "   ",
            }
        )
        self.assertFalse(serializer.is_valid())

    def test_edit_ingredient_zonder_wijzigveld_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "edit_ingredient", "recipe_index": 0, "ingredient_index": 0}
        )
        self.assertFalse(serializer.is_valid())

    def test_geldige_gram_edit(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "amount_grams": 700,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_amount_grams_kleiner_gelijk_nul_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 0,
                "amount_grams": 0,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("amount_grams", serializer.errors)

    def test_percentage_en_amount_grams_samen_geweigerd(self) -> None:
        # Dubbelzinnig: kies één bron (een %-edit wordt intern al een gram-edit).
        serializer = ReviewEditSerializer(
            data={
                "action": "edit_ingredient",
                "recipe_index": 0,
                "ingredient_index": 1,
                "percentage": 70,
                "amount_grams": 700,
            }
        )
        self.assertFalse(serializer.is_valid())

    def test_rename_zonder_nieuwe_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "resolve_conflict", "recipe_index": 0, "conflict_resolution": "rename"}
        )
        self.assertFalse(serializer.is_valid())

    def test_resolve_flag_vereist_index_en_resolutie(self) -> None:
        serializer = ReviewEditSerializer(data={"action": "resolve_flag", "flag_index": 0})
        self.assertFalse(serializer.is_valid())

    def test_mark_soak_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "mark_soak",
                "recipe_index": 0,
                "ingredient_index": 1,
                "is_soak": True,
            }
        )
        self.assertTrue(serializer.is_valid())

    def test_mark_soak_vereist_is_soak(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "mark_soak", "recipe_index": 0, "ingredient_index": 1}
        )
        self.assertFalse(serializer.is_valid())

    def test_link_existing_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "link_existing", "child_name": "Levain", "existing_recipe_id": 42}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_link_existing_zonder_recept_id_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(data={"action": "link_existing", "child_name": "Levain"})
        self.assertFalse(serializer.is_valid())

    def test_move_under_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "move_under",
                "child_name": "Rogge desem",
                "new_parent_name": "Voordeeg",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_move_under_zonder_nieuwe_ouder_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "move_under", "child_name": "Rogge desem"}
        )
        self.assertFalse(serializer.is_valid())

    def test_resolve_component_conflict_rename_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "resolve_component_conflict",
                "component_name": "Soaker",
                "conflict_resolution": "rename",
                "new_name": "Soaker (import)",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_resolve_component_conflict_zonder_component_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "resolve_component_conflict",
                "conflict_resolution": "rename",
                "new_name": "Soaker (import)",
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("component_name", str(serializer.errors))

    def test_resolve_component_conflict_rename_zonder_nieuwe_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "resolve_component_conflict",
                "component_name": "Soaker",
                "conflict_resolution": "rename",
            }
        )
        self.assertFalse(serializer.is_valid())

    def test_resolve_component_conflict_whitespace_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "resolve_component_conflict",
                "component_name": "Soaker",
                "conflict_resolution": "rename",
                "new_name": "   ",
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("new_name", str(serializer.errors))

    def test_group_to_component_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [1, 2],
                "component_name": "Voordeeg",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_group_to_component_rol_afwerking_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [1, 2],
                "component_name": "Zaden-topping",
                "component_role": "afwerking",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_group_to_component_onbekende_rol_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [1, 2],
                "component_name": "Mix",
                "component_role": "basisdeeg",
            }
        )
        self.assertFalse(serializer.is_valid())

    def test_group_to_component_lege_naam_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [1, 2],
                "component_name": "   ",
            }
        )
        self.assertFalse(serializer.is_valid())

    def test_group_to_component_lege_selectie_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={
                "action": "group_to_component",
                "recipe_index": 0,
                "ingredient_indices": [],
                "component_name": "Voordeeg",
            }
        )
        self.assertFalse(serializer.is_valid())

    def test_group_to_component_zonder_velden_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(data={"action": "group_to_component", "recipe_index": 0})
        self.assertFalse(serializer.is_valid())

    def test_delete_ingredients_geldig(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "delete_ingredients", "recipe_index": 0, "ingredient_indices": [1, 2]}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_delete_ingredients_lege_selectie_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(
            data={"action": "delete_ingredients", "recipe_index": 0, "ingredient_indices": []}
        )
        self.assertFalse(serializer.is_valid())

    def test_delete_ingredients_zonder_indices_geweigerd(self) -> None:
        serializer = ReviewEditSerializer(data={"action": "delete_ingredients", "recipe_index": 0})
        self.assertFalse(serializer.is_valid())


class ConfirmImportSerializerTests(SimpleTestCase):
    def test_leeg_is_geldig(self) -> None:
        self.assertTrue(ConfirmImportSerializer(data={}).is_valid())

    def test_recipe_indices_lijst_geldig(self) -> None:
        self.assertTrue(ConfirmImportSerializer(data={"recipe_indices": [0, 2]}).is_valid())

    def test_negatieve_index_geweigerd(self) -> None:
        self.assertFalse(ConfirmImportSerializer(data={"recipe_indices": [-1]}).is_valid())


class ConfirmConventionSerializerTests(SimpleTestCase):
    def test_geldige_conventie(self) -> None:
        serializer = ConfirmConventionSerializer(
            data={
                "summary": "Alle bloem 100%",
                "flour_basis": "total_flour",
                "recipe_type": "dough",
            }
        )
        self.assertTrue(serializer.is_valid())

    def test_lege_zin_geweigerd(self) -> None:
        # Buitendeur fail-closed: een conventie zonder leesbare zin is ongeldig.
        self.assertFalse(ConfirmConventionSerializer(data={"summary": ""}).is_valid())

    def test_onbekende_basis_geweigerd(self) -> None:
        self.assertFalse(
            ConfirmConventionSerializer(
                data={"summary": "x", "flour_basis": "verzonnen"}
            ).is_valid()
        )


class RecipeImportLinkProductSerializerTests(SimpleTestCase):
    """Buitendeur klaar-scherm: koppel een recept aan bestaande producten."""

    def test_geldig(self) -> None:
        serializer = RecipeImportLinkProductSerializer(data={"recipe_id": 1, "product_ids": [2, 3]})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_lege_productkeuze_geweigerd(self) -> None:
        serializer = RecipeImportLinkProductSerializer(data={"recipe_id": 1, "product_ids": []})
        self.assertFalse(serializer.is_valid())

    def test_zonder_recept_geweigerd(self) -> None:
        serializer = RecipeImportLinkProductSerializer(data={"product_ids": [2]})
        self.assertFalse(serializer.is_valid())
        self.assertIn("recipe_id", serializer.errors)
