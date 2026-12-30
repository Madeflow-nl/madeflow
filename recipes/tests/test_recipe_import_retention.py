"""Tests voor de bronbestand-retentie (recepten-import).

Het `purge_recipe_import_files`-commando verwijdert het geuploade bronbestand
90 dagen na de import; het `RecipeImport`-record blijft als lichte audit. Deze
tests bevriezen de tijd via `FrozenTimeMixin` (geen live klok, determinisme-
guardrail) en verouderen records via `.update(created_at=...)` omdat `created_at`
`auto_now_add` is en een meegegeven waarde bij create negeert.
"""

from __future__ import annotations

from io import StringIO
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models_import import RecipeImport, RecipeImportKind, RecipeImportStatus

RETENTION_DAYS = 90


class RecipeImportRetentionTests(FrozenTimeMixin, MadeFlowTestCase):
    """Het bronbestand verdwijnt na 90 dagen, het record blijft."""

    def _make_import(self, *, days_old: int, empty: bool = False) -> RecipeImport:
        """Maak een RecipeImport en zet ``created_at`` op *days_old* dagen geleden."""
        recipe_import = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="zaterdag.xlsx",
            source_file=SimpleUploadedFile("zaterdag.xlsx", b"binaire-inhoud"),
            kind=RecipeImportKind.EXCEL,
            status=RecipeImportStatus.CONFIRMED,
            created_by=self.user,
        )
        if empty:
            recipe_import.source_file.delete(save=False)
            recipe_import.source_file = ""
            recipe_import.save(update_fields=["source_file"])
        # auto_now_add negeert een create-waarde -> ouder maken via update().
        RecipeImport.objects.filter(pk=recipe_import.pk).update(
            created_at=self._fixed_now_minus(days_old)
        )
        recipe_import.refresh_from_db()
        return recipe_import

    def _run(self, *args: Any) -> str:
        out = StringIO()
        call_command("purge_recipe_import_files", *args, stdout=out)
        return out.getvalue()

    def test_old_import_file_removed_record_kept(self) -> None:
        recipe_import = self._make_import(days_old=RETENTION_DAYS + 1)
        storage = recipe_import.source_file.storage
        old_name = recipe_import.source_file.name
        self.assertTrue(storage.exists(old_name))

        self._run()

        recipe_import.refresh_from_db()
        # Bestand weg uit storage en veld geleegd.
        self.assertFalse(recipe_import.source_file)
        self.assertFalse(storage.exists(old_name))
        # Record + status blijven (lichte audit intact).
        self.assertTrue(RecipeImport.objects.filter(pk=recipe_import.pk).exists())
        self.assertEqual(recipe_import.status, RecipeImportStatus.CONFIRMED)
        self.assertEqual(recipe_import.source_filename, "zaterdag.xlsx")

    def test_recent_import_file_kept(self) -> None:
        recipe_import = self._make_import(days_old=RETENTION_DAYS - 1)
        storage = recipe_import.source_file.storage
        name = recipe_import.source_file.name

        self._run()

        recipe_import.refresh_from_db()
        self.assertTrue(recipe_import.source_file)
        self.assertTrue(storage.exists(name))

    def test_already_empty_is_idempotent(self) -> None:
        recipe_import = self._make_import(days_old=RETENTION_DAYS + 1, empty=True)

        # Twee keer draaien mag geen fout geven op het al-lege veld.
        self._run()
        self._run()

        recipe_import.refresh_from_db()
        self.assertFalse(recipe_import.source_file)
        self.assertTrue(RecipeImport.objects.filter(pk=recipe_import.pk).exists())

    def test_dry_run_reports_without_deleting(self) -> None:
        recipe_import = self._make_import(days_old=RETENTION_DAYS + 1)
        storage = recipe_import.source_file.storage
        name = recipe_import.source_file.name

        output = self._run("--dry-run")

        recipe_import.refresh_from_db()
        # Niets verwijderd, wel gerapporteerd.
        self.assertTrue(recipe_import.source_file)
        self.assertTrue(storage.exists(name))
        self.assertIn("1", output)
