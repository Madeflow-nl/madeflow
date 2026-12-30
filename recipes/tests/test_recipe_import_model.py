"""Tests voor het RecipeImport staging-model (recepten-import).

Dekt aanmaken met verplichte velden, de status-default, de onraadbare
opslagnaam van het bronbestand en tenant-isolatie op de doel-tenant.
"""

from __future__ import annotations

from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from recipes.models_import import RecipeImport, RecipeImportKind, RecipeImportStatus


class RecipeImportModelTests(TwoTenantTestCase):
    """Model-gedrag van RecipeImport, inclusief cross-tenant isolatie."""

    def _make_import(self, tenant: Tenant, **overrides: Any) -> RecipeImport:
        """Maak een RecipeImport met geldige verplichte velden voor *tenant*."""
        defaults: dict[str, Any] = {
            "tenant": tenant,
            "source_filename": "zaterdag-recepten.xlsx",
            "source_file": SimpleUploadedFile("zaterdag-recepten.xlsx", b"binair"),
            "kind": RecipeImportKind.EXCEL,
            "created_by": self.user,
        }
        defaults.update(overrides)
        return RecipeImport.objects.create(**defaults)

    def test_create_with_required_fields(self) -> None:
        imp = self._make_import(self.tenant)

        self.assertIsNotNone(imp.pk)
        self.assertEqual(imp.tenant, self.tenant)
        self.assertEqual(imp.source_filename, "zaterdag-recepten.xlsx")
        self.assertEqual(imp.kind, RecipeImportKind.EXCEL)
        self.assertEqual(imp.created_by, self.user)
        # raw_parse default = lege dict, error_message default = lege string.
        self.assertEqual(imp.raw_parse, {})
        self.assertEqual(imp.error_message, "")

    def test_status_default_is_uploaded(self) -> None:
        imp = self._make_import(self.tenant)

        self.assertEqual(imp.status, RecipeImportStatus.UPLOADED)

    def test_source_file_stored_with_unguessable_name(self) -> None:
        imp = self._make_import(self.tenant)

        # Tenant-gescopt pad, en de raadbare originele naam zit NIET in de opslagnaam
        # (media wordt zonder auth geserveerd).
        self.assertTrue(
            imp.source_file.name.startswith(f"tenants/{self.tenant.pk}/recipe_imports/")
        )
        self.assertNotIn("zaterdag-recepten", imp.source_file.name)
        self.assertTrue(imp.source_file.name.endswith(".xlsx"))

    def test_tenant_isolation(self) -> None:
        imp = self._make_import(self.tenant)

        # Zichtbaar via de eigen tenant, onzichtbaar via de andere tenant.
        self.assertIn(imp, RecipeImport.objects.for_tenant(self.tenant))
        self.assertNotIn(imp, RecipeImport.objects.for_tenant(self.other_tenant))

    def test_str_toont_naam_en_status(self) -> None:
        imp = self._make_import(self.tenant)

        self.assertEqual(str(imp), "zaterdag-recepten.xlsx (Geüpload)")
