"""Tests voor de ingest-service (bestand -> genormaliseerde invoer).

Draait op de echte fixture-bestanden in ``fixtures/recepten_import/``: de
zaterdag-Excel (4 tabs, formules) en de Kokos-Makronen-foto, plus een mini-PDF
voor de document-block-shape. Mockt niets; de ingest raakt geen Claude-call.
"""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from core.test_base import MadeFlowTestCase, alleen_linux_xlsx
from recipes.models_import import RecipeImport, RecipeImportKind
from recipes.services.recipe_import.ingest import (
    IngestError,
    flatten_excel,
    ingest,
    to_document_block,
    to_image_block,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "recepten_import"


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RecipeImportIngestTests(MadeFlowTestCase):
    """Ingest van Excel/foto/PDF + de foutpaden."""

    def _make_import(self, fixture_name: str, kind: str) -> RecipeImport:
        path = FIXTURES / fixture_name
        upload = SimpleUploadedFile(fixture_name, path.read_bytes())
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename=fixture_name,
            source_file=upload,
            kind=kind,
            created_by=self.user,
        )

    # --- Excel platslaan -------------------------------------------------

    @alleen_linux_xlsx
    def test_flatten_excel_bevat_tabs_waarde_en_formule_uitkomst(self) -> None:
        text = flatten_excel(FIXTURES / "zaterdag.xlsx")

        # Alle 4 tabnamen.
        for tab in ("Bestellingen", "Bak", "Deegschema", "particulier"):
            self.assertIn(tab, text)
        # Een bekende cel-waarde.
        self.assertIn("wit desembrood", text)
        # Een formule-UITKOMST (Deegschema G12 = SUM van de percentages), niet de formule zelf.
        self.assertIn("214.4", text)

    # --- Content-blocks --------------------------------------------------

    def test_to_image_block_shape_en_media_type(self) -> None:
        block = to_image_block(FIXTURES / "kokos_makronen.jpg")

        self.assertEqual(block["type"], "image")
        source = block["source"]
        assert isinstance(source, dict)
        self.assertEqual(source["type"], "base64")
        self.assertEqual(source["media_type"], "image/jpeg")
        # data is geldige, niet-lege base64.
        self.assertTrue(base64.standard_b64decode(source["data"]))

    def test_to_document_block_shape_en_media_type(self) -> None:
        block = to_document_block(FIXTURES / "sample.pdf")

        self.assertEqual(block["type"], "document")
        source = block["source"]
        assert isinstance(source, dict)
        self.assertEqual(source["type"], "base64")
        self.assertEqual(source["media_type"], "application/pdf")
        self.assertTrue(base64.standard_b64decode(source["data"]))

    # --- ingest() dispatch voor elk van de drie soorten ------------------

    @alleen_linux_xlsx
    def test_ingest_excel_levert_platte_tekst(self) -> None:
        result = ingest(self._make_import("zaterdag.xlsx", RecipeImportKind.EXCEL))

        self.assertEqual(result.kind, RecipeImportKind.EXCEL)
        assert isinstance(result.payload, str)
        self.assertIn("Bestellingen", result.payload)

    def test_ingest_foto_levert_image_block(self) -> None:
        result = ingest(self._make_import("kokos_makronen.jpg", RecipeImportKind.FOTO))

        self.assertEqual(result.kind, RecipeImportKind.FOTO)
        assert isinstance(result.payload, dict)
        self.assertEqual(result.payload["type"], "image")

    def test_ingest_pdf_levert_document_block(self) -> None:
        result = ingest(self._make_import("sample.pdf", RecipeImportKind.PDF))

        self.assertEqual(result.kind, RecipeImportKind.PDF)
        assert isinstance(result.payload, dict)
        self.assertEqual(result.payload["type"], "document")

    # --- Foutpaden (misbruikscenario's) ----------------------------------

    def test_flatten_excel_op_foto_geeft_nette_fout(self) -> None:
        # Excel-pad op een foto: geen stacktrace-lek, wel een nette IngestError.
        with self.assertRaises(IngestError):
            flatten_excel(FIXTURES / "kokos_makronen.jpg")

    def test_flatten_excel_op_corrupt_bestand_geeft_nette_fout(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as tmp:
            tmp.write(b"dit is geen geldige xlsx")
            tmp.flush()
            with self.assertRaises(IngestError):
                flatten_excel(tmp.name)

    def test_to_image_block_onbekend_type_geeft_nette_fout(self) -> None:
        with self.assertRaises(IngestError):
            to_image_block(FIXTURES / "sample.pdf")

    def test_ingest_onbekend_kind_geeft_nette_fout(self) -> None:
        # kind is varchar(10); een onbekende-maar-passende waarde test het
        # ingest-foutpad zonder op de kolomlengte te stranden.
        imp = self._make_import("sample.pdf", "onbekend")
        with self.assertRaises(IngestError):
            ingest(imp)
