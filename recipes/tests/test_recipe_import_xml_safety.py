"""Foutgrenzen van upload en opgeslagen XLSX, met kleine synthetische inhoud."""

from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from core.test_base import MadeFlowTestCase, alleen_linux_xlsx
from recipes.models_import import RecipeImport, RecipeImportKind, RecipeImportStatus

_FIXTURE = Path(__file__).parent / "fixtures/recepten_import/zaterdag.xlsx"
_KICK = "recipes.views.recipe_import.kick_parse"


def _changed_xml(xml: bytes) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(_FIXTURE) as original, zipfile.ZipFile(output, "w") as changed:
        for member in original.infolist():
            raw = xml if member.filename == "xl/worksheets/sheet1.xml" else original.read(member)
            changed.writestr(member, raw)
    return output.getvalue()


class RecipeImportXmlSafetyTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.media.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.url = reverse("recipes:recipe_import_upload")

    def test_verboden_xml_geeft_400_zonder_bestand_record_of_worker(self) -> None:
        for xml in (b"<!DOCTYPE worksheet><worksheet/>", b"<worksheet>"):
            with self.subTest(xml=xml), patch(_KICK) as kick:
                response = self.client.post(
                    self.url,
                    {
                        "source_file": SimpleUploadedFile("test.xlsx", _changed_xml(xml)),
                        "tenant_id": self.tenant.pk,
                    },
                )
                self.assertEqual(response.status_code, 400)
                self.assertFalse(RecipeImport.objects.for_tenant(self.tenant).exists())
                self.assertFalse(list(Path(self.media.name).rglob("*")))
                kick.assert_not_called()

    def test_corrupt_legacy_xml_wordt_error_zonder_ai_call(self) -> None:
        record = RecipeImport.objects.create(
            tenant=self.tenant,
            created_by=self.user,
            kind=RecipeImportKind.EXCEL,
            source_filename="legacy.xlsx",
            source_file=SimpleUploadedFile("legacy.xlsx", _changed_xml(b"<worksheet>")),
        )
        with patch("recipes.management.commands.parse_recipe_import.parse") as parse:
            call_command("parse_recipe_import", record.pk, stdout=io.StringIO())
        record.refresh_from_db()
        self.assertEqual(record.status, RecipeImportStatus.ERROR)
        self.assertEqual(record.raw_parse, {})
        parse.assert_not_called()

    @alleen_linux_xlsx
    def test_snellere_workerfout_wordt_niet_door_view_overschreven(self) -> None:
        def fail_immediately(pk: int) -> None:
            RecipeImport.objects.for_tenant(self.tenant).filter(pk=pk).update(
                status=RecipeImportStatus.ERROR, error_message="Synthetische parserfout."
            )

        with patch(_KICK, side_effect=fail_immediately):
            response = self.client.post(
                self.url,
                {
                    "source_file": SimpleUploadedFile("test.xlsx", _FIXTURE.read_bytes()),
                    "tenant_id": self.tenant.pk,
                },
            )
        self.assertEqual(response.status_code, 201)
        record = RecipeImport.objects.for_tenant(self.tenant).get(pk=response.json()["import_id"])
        self.assertEqual(record.status, RecipeImportStatus.ERROR)
