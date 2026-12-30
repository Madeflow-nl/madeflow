"""Tests voor de massabalans-PDF-export (sourcing C8d)."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from sourcing.pdf.massabalans_pdf import build_massabalans_pdf
from sourcing.services.massabalans import DriftStatus, MassabalansRegel


def _regel() -> MassabalansRegel:
    return MassabalansRegel(
        ingredient_id=1,
        naam="Bio Tarwebloem",
        ingekocht_g=Decimal("50000"),
        verbruikt_g=Decimal("36000"),
        verwacht_g=Decimal("14000"),
        geteld_g=Decimal("13800"),
        drift_g=Decimal("-200"),
        meetbaar=True,
        drift_status=DriftStatus.BINNEN_MARGE,
    )


class BuildPdfTests(SimpleTestCase):
    def test_levert_pdf_bytes(self) -> None:
        content = build_massabalans_pdf(
            [_regel()],
            bakkerij="Bakkerij De Korenschoof",
            periode_label="Mei 2026 (1 mei - 31 mei 2026)",
            gegenereerd="15-06-2026 10:00",
        )

        self.assertTrue(content.startswith(b"%PDF"))
        self.assertGreater(len(content), 1000)

    def test_lege_periode_blijft_geldige_pdf(self) -> None:
        content = build_massabalans_pdf(
            [], bakkerij="Lege Bakker", periode_label="Juni 2026", gegenereerd="15-06-2026 10:00"
        )

        self.assertTrue(content.startswith(b"%PDF"))
