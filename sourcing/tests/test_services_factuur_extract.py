"""Tests voor het lezen van een inkoopfactuur (met een fake client, geen echte AI-call)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from django.test import SimpleTestCase

from sourcing.services.factuur_extract import (
    build_factuur_content,
    extract_factuur,
    to_extractie,
)
from sourcing.services.pakbon_extract import PakbonExtractError


class FakeClient:
    """Geeft precies terug wat de test wil zien; legt de content vast voor inspectie."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.content: list[dict[str, Any]] | None = None

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        self.content = content
        return self.payload


def _payload(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "leverancier": "Landgoud",
        "factuurdatum": "2026-09-25",
        "factuurnummer": "2026-4471",
        "totaal": 455.7,
        "totaal_incl_btw": True,
        "leesbaar": True,
        "regels": [
            {
                "ruwe_naam": "Speltbloem",
                "hoeveelheid": 4,
                "eenheid": "zak",
                "leverdatum": "2026-09-08",
                "prijs": 38.5,
                "prijs_soort": "per_stuk",
                "prijs_incl_btw": True,
                "zeker": True,
            }
        ],
    }
    data.update(overrides)
    return data


class ToExtractieTests(SimpleTestCase):
    def test_kop_en_regels_komen_door(self) -> None:
        extractie = to_extractie(_payload())

        self.assertEqual(extractie.leverancier, "Landgoud")
        self.assertEqual(extractie.factuurnummer, "2026-4471")
        self.assertEqual(extractie.totaal, 455.7)
        self.assertTrue(extractie.totaal_incl_btw)
        self.assertEqual(len(extractie.regels), 1)
        self.assertEqual(extractie.regels[0].prijs_soort, "per_stuk")

    def test_onleesbare_factuur_levert_geen_regels(self) -> None:
        """Fail-closed: liever niets dan verzonnen regels."""
        extractie = to_extractie(_payload(leesbaar=False))

        self.assertFalse(extractie.leesbaar)
        self.assertEqual(extractie.regels, [])

    def test_kop_blijft_bruikbaar_bij_een_onleesbare_factuur(self) -> None:
        """De datum en leverancier kunnen leesbaar zijn terwijl de regels dat niet zijn."""
        extractie = to_extractie(_payload(leesbaar=False))

        self.assertEqual(extractie.leverancier, "Landgoud")
        self.assertEqual(extractie.factuurdatum, "2026-09-25")

    def test_regel_zonder_naam_valt_weg(self) -> None:
        extractie = to_extractie(_payload(regels=[{"ruwe_naam": "  ", "prijs": 10}]))

        self.assertEqual(extractie.regels, [])

    def test_tekst_in_een_getalveld_wordt_nooit_nul(self) -> None:
        """Een onleesbaar bedrag blijft leeg; 0 zou een echte prijs suggereren."""
        extractie = to_extractie(_payload(totaal="onleesbaar"))

        self.assertIsNone(extractie.totaal)

    def test_ontbrekende_leverdatum_blijft_leeg(self) -> None:
        regels = [
            {
                "ruwe_naam": "Speltbloem",
                "hoeveelheid": 4,
                "eenheid": "zak",
                "leverdatum": None,
                "prijs": 38.5,
                "prijs_soort": "per_stuk",
                "prijs_incl_btw": True,
                "zeker": True,
            }
        ]

        extractie = to_extractie(_payload(regels=regels))

        self.assertIsNone(extractie.regels[0].leverdatum)


class BuildFactuurContentTests(SimpleTestCase):
    def test_pdf_gaat_als_document_mee(self) -> None:
        """Een PDF-factuur hoort als document-block, niet als afbeelding."""
        with tempfile.TemporaryDirectory() as tmp:
            pad = Path(tmp) / "factuur.pdf"
            pad.write_bytes(b"%PDF-1.4\n%mini\n")

            content = build_factuur_content(pad)

        self.assertEqual(content[0]["type"], "document")
        self.assertIn("inkoopfactuur", content[1]["text"])


class ExtractFactuurTests(SimpleTestCase):
    def test_onleesbaar_bestand_komt_fail_closed_door(self) -> None:
        client = FakeClient(_payload())

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(PakbonExtractError):
                extract_factuur(Path(tmp) / "bestaat-niet.pdf", client=client)

    def test_gelezen_factuur_komt_als_extractie_terug(self) -> None:
        client = FakeClient(_payload())

        with tempfile.TemporaryDirectory() as tmp:
            pad = Path(tmp) / "factuur.pdf"
            pad.write_bytes(b"%PDF-1.4\n%mini\n")

            extractie = extract_factuur(pad, client=client)

        self.assertTrue(extractie.leesbaar)
        self.assertEqual(extractie.leverancier, "Landgoud")
