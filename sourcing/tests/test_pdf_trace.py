"""Tests voor de trace-PDF-export (sourcing C10c).

Pure builder-tests (geen DB): we voeren de display-dicts in die ``views_trace`` maakt en
controleren dat er geldige PDF-bytes (%PDF) uit komen - ook bij lege/randgevallen.
"""

from __future__ import annotations

from typing import Any

from django.test import SimpleTestCase

from sourcing.pdf.trace_pdf import build_trace_terug_pdf, build_trace_vooruit_pdf


def _terug_display(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "product_naam": "Bio Volkorenbrood",
        "bakdag": "14 mei 2026",
        "ingredienten": [
            {
                "naam": "Bio Tarwebloem",
                "is_organic": True,
                "hoeveelheid": "2,4 kg/stuk",
                "leveringen": [
                    {
                        "datum": "12 mei 2026",
                        "leverancier": "Meneba",
                        "traceercode": "BL-2024-0312",
                        "hoeveelheid": "25 kg",
                        "dekt_bakdag": True,
                    },
                    {
                        "datum": "1 mei 2026",
                        "leverancier": "Meneba",
                        "traceercode": "",
                        "hoeveelheid": "25 kg",
                        "dekt_bakdag": False,
                    },
                ],
            },
            {"naam": "Water", "is_organic": False, "hoeveelheid": "1,5 kg/stuk", "leveringen": []},
        ],
    }
    base.update(overrides)
    return base


def _vooruit_display(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "leveringsdatum": "1 mei 2026",
        "leverancier": "Meneba",
        "traceercode": "BL-2024-0312",
        "ingredienten": [
            {
                "naam": "Bio Tarwebloem",
                "venster": "1 mei - 12 mei 2026",
                "producten": [{"naam": "Bio Volkorenbrood", "aantal": 7}],
            }
        ],
    }
    base.update(overrides)
    return base


class BuildTraceTerugPdfTests(SimpleTestCase):
    def test_levert_pdf_bytes(self) -> None:
        content = build_trace_terug_pdf(
            _terug_display(), bakkerij="Bakkerij De Korenschoof", gegenereerd="16-06-2026 10:00"
        )

        self.assertTrue(content.startswith(b"%PDF"))
        self.assertGreater(len(content), 1000)

    def test_bio_zonder_levering_blijft_geldige_pdf(self) -> None:
        display = _terug_display(
            ingredienten=[
                {
                    "naam": "Bio Spelt",
                    "is_organic": True,
                    "hoeveelheid": "0,3 kg/stuk",
                    "leveringen": [],
                }
            ]
        )
        content = build_trace_terug_pdf(display, bakkerij="X", gegenereerd="16-06-2026 10:00")

        self.assertTrue(content.startswith(b"%PDF"))

    def test_geen_recept_blijft_geldige_pdf(self) -> None:
        content = build_trace_terug_pdf(
            _terug_display(ingredienten=[]), bakkerij="X", gegenereerd="16-06-2026 10:00"
        )

        self.assertTrue(content.startswith(b"%PDF"))


class BuildTraceVooruitPdfTests(SimpleTestCase):
    def test_levert_pdf_bytes(self) -> None:
        content = build_trace_vooruit_pdf(
            _vooruit_display(), bakkerij="Bakkerij De Korenschoof", gegenereerd="16-06-2026 10:00"
        )

        self.assertTrue(content.startswith(b"%PDF"))
        self.assertGreater(len(content), 1000)

    def test_lege_levering_blijft_geldige_pdf(self) -> None:
        content = build_trace_vooruit_pdf(
            _vooruit_display(leverancier=None, traceercode="", ingredienten=[]),
            bakkerij="X",
            gegenereerd="16-06-2026 10:00",
        )

        self.assertTrue(content.startswith(b"%PDF"))
