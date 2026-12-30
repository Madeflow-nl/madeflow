"""De kop van de productielijst schrijft de datum in het Nederlands.

De renderer gebruikte `strftime("%A ... %B ...")`; dat volgt de OS-locale van
de container en printte op productie "Saturday 29 August 2026". Met Django's
`date_format` is de uitkomst OS-onafhankelijk Nederlands.
"""

from __future__ import annotations

from datetime import date
from io import BytesIO

from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from production.dataclasses import ProductionContext, TotalData
from production.pdfs.productielijst_pdf import generate_productielijst_pdf


class PdfDatumNederlandsTests(MadeFlowTestCase):
    """Datumregel van de productielijst, met vaste datums."""

    def _context(self, days: list[date]) -> ProductionContext:
        """Lege context: de datumregel wordt ook zonder producten gerenderd."""
        return ProductionContext(
            days=days,
            categories=[],
            day_totals={day: TotalData() for day in days},
            grand_total=TotalData(),
        )

    @staticmethod
    def _pdf_text(pdf: bytes) -> str:
        reader = PdfReader(BytesIO(pdf))
        return "\n".join(page.extract_text() for page in reader.pages)

    def test_productielijst_single_day_names_weekday_and_month_in_dutch(self) -> None:
        ctx = self._context([date(2026, 8, 29)])

        text = self._pdf_text(generate_productielijst_pdf(ctx, self.tenant))

        self.assertIn("zaterdag 29 augustus 2026", text)
        self.assertNotIn("Saturday", text)
        self.assertNotIn("August", text)

    def test_productielijst_multi_day_names_both_days_in_dutch(self) -> None:
        ctx = self._context([date(2026, 8, 29), date(2026, 8, 30)])

        text = self._pdf_text(generate_productielijst_pdf(ctx, self.tenant))

        self.assertIn("zaterdag 29 augustus t/m zondag 30 augustus 2026", text)
        self.assertNotIn("Sunday", text)
