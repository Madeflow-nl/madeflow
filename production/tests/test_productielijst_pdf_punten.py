"""Productielijst-pdf met een kolom per eigen verkooppunt tussen Los en Totaal."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO

from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from orders.pdf.shared import load_colors
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    PuntAantal,
    TotalData,
)
from production.pdfs import productielijst_pdf as bouwer
from production.pdfs.productielijst_pdf import generate_productielijst_pdf
from production.services import get_production_context

START = date(2026, 11, 20)  # vrijdag
STAAND = (595.28, 841.89)


def _dag(besteld: int, los: int, **punten: int) -> DayQuantities:
    """Eén dag: ``besteld`` door klanten, ``punten`` als naam=aantal (underscore = spatie)."""
    per_punt = tuple(
        PuntAantal(naam=naam.replace("_", " "), aantal=aantal) for naam, aantal in punten.items()
    )
    intern = sum(punten.values())
    return DayQuantities(
        order_qty=besteld + intern,
        stock_qty=los,
        total=besteld + intern + los,
        intern_qty=intern,
        intern_per_punt=per_punt,
    )


def _context(products: dict[str, list[DayQuantities]]) -> ProductionContext:
    num_days = len(next(iter(products.values())))
    days = [START + timedelta(days=i) for i in range(num_days)]
    day_totals = {day: TotalData() for day in days}
    grand = TotalData()
    rows: list[ProductData] = []
    for index, (name, per_dag) in enumerate(products.items()):
        product_total = TotalData()
        for day, dq in zip(days, per_dag, strict=True):
            for total in (product_total, day_totals[day], grand):
                total.order += dq.order_qty
                total.stock += dq.stock_qty
                total.total += dq.total
        rows.append(
            ProductData(
                product_id=index + 1,
                product_name=name,
                has_recipe=False,
                weight_grams=None,
                per_day=dict(zip(days, per_dag, strict=True)),
                grand_total=product_total,
            )
        )
    categorie = CategoryData(
        name="Brood",
        display_order=0,
        products=rows,
        day_totals=day_totals,
        category_grand_total=grand,
    )
    return ProductionContext(
        days=days, categories=[categorie], day_totals=day_totals, grand_total=grand
    )


def _cel(waarde: object) -> str:
    """Celtekst op één regel (een puntnaam in de kop mag over twee regels breken)."""
    return waarde.replace("\n", " ") if isinstance(waarde, str) else ""


def _getallen(tabel: object, punten: int) -> list[list[str]]:
    """Rijen zonder de vakjeskolom die elke dag na Totaal heeft."""
    per_dag = bouwer.COLS_PER_DAY + punten + 1
    return [
        [_cel(rij[0])] + [_cel(c) for i, c in enumerate(rij[1:], start=1) if i % per_dag != 0]
        for rij in tabel._cellvalues  # type: ignore[attr-defined]
    ]


class PuntKolomTests(MadeFlowTestCase):
    def _rijen(self, ctx: ProductionContext) -> list[list[str]]:
        tabel = bouwer._story(ctx, STAAND, load_colors(tenant=self.tenant))[0]
        return _getallen(tabel, len(bouwer._punten(ctx)))

    def _tekst(self, ctx: ProductionContext) -> str:
        reader = PdfReader(BytesIO(generate_productielijst_pdf(ctx, self.tenant)))
        return "\n".join(page.extract_text() for page in reader.pages)

    def test_zonder_punten_de_huidige_kolommen(self) -> None:
        ctx = _context({"Testbrood": [_dag(3, 2)]})
        rijen = self._rijen(ctx)
        self.assertEqual(rijen[1][1:], ["Besteld", "Los", "Totaal"])
        self.assertEqual(rijen[3][1:], ["3", "2", "5"])
        self.assertEqual(rijen[-1][1:], ["3", "2", "5"])

    def test_een_punt_tussen_los_en_totaal(self) -> None:
        ctx = _context({"Testbrood": [_dag(3, 2, Markt_Teststad=6)]})
        rijen = self._rijen(ctx)
        self.assertEqual(rijen[1][1:], ["Besteld", "Los", "Markt Teststad", "Totaal"])
        # Besteld is alleen klanten; het punt staat apart, het totaal is alles.
        self.assertEqual(rijen[3][1:], ["3", "2", "6", "11"])
        self.assertEqual(rijen[-1][1:], ["3", "2", "6", "11"])

    def test_twee_punten_op_naam_en_per_dag(self) -> None:
        ctx = _context(
            {
                "Testbrood": [_dag(1, 0, Winkel_Teststad=4), _dag(0, 0, Markt_Teststad=2)],
                "Testbol": [_dag(2, 1, Markt_Teststad=5), _dag(0, 3)],
            }
        )
        rijen = self._rijen(ctx)
        labels = ["Besteld", "Los", "Markt Teststad", "Winkel Teststad", "Totaal"]
        self.assertEqual(rijen[1][1:], labels * 2)
        self.assertEqual(rijen[3][1:], ["1", "", "", "4", "5", "", "", "2", "", "2"])
        self.assertEqual(rijen[4][1:], ["2", "1", "5", "", "8", "", "3", "", "", "3"])
        self.assertEqual(rijen[-1][1:], ["3", "1", "5", "4", "13", "", "3", "2", "", "5"])

    def test_alleen_punten_met_aantallen_in_de_periode(self) -> None:
        ctx = _context({"Testbrood": [_dag(3, 0), _dag(0, 2)]})
        self.assertEqual(bouwer._punten(ctx), ())

    def test_puntnaam_staat_op_de_pdf(self) -> None:
        ctx = _context({"Testbrood": [_dag(3, 2, Markt_Teststad=6)]})
        tekst = self._tekst(ctx)
        self.assertIn("Markt", tekst)
        self.assertIn("Teststad", tekst)

    def test_lange_puntnaam_breekt_en_blijft_in_de_kolom(self) -> None:
        naam = "Markt Teststad Zuid aan de Haven"
        ctx = _context({"Testbrood": [_dag(1, 0, **{naam.replace(" ", "_"): 2})] * 7})
        tabel = bouwer._story(ctx, (841.89, 595.28), load_colors(tenant=self.tenant))[0]
        kop = tabel._cellvalues[1][3]
        self.assertLessEqual(len(kop.split("\n")), bouwer.PUNT_LABEL_LINES)
        self.assertTrue(kop.startswith("Markt"))


class IndelingTests(MadeFlowTestCase):
    def _dagen(self, n: int) -> list[date]:
        return [START + timedelta(days=i) for i in range(n)]

    def test_zonder_punten_de_vaste_indeling(self) -> None:
        for n, verwacht in ((1, (True, 3)), (3, (True, 3)), (4, (False, 7)), (10, (False, 7))):
            self.assertEqual(bouwer._indeling(self._dagen(n), ())[:2], verwacht)

    def test_week_zonder_punten_een_blad_met_smalle_koppen(self) -> None:
        # De productowner 19 dec "5b": "Besteld" past liggend bij 7 dagen niet; dan "Best." en een
        # smallere vakjeskolom, en de week blijft op een blad.
        self.assertEqual(bouwer._indeling(self._dagen(7), ())[2], bouwer.SMAL)
        self.assertEqual(bouwer._indeling(self._dagen(2), ())[2], bouwer.VOLUIT)
        self.assertFalse(bouwer._koppen_passen(841.89, 7, ()))
        self.assertTrue(bouwer._koppen_passen(841.89, 7, (), bouwer.SMAL))
        ctx = _context({"Testbrood": [_dag(1, 2)] * 7})
        tabel = bouwer._story(ctx, (841.89, 595.28), load_colors(tenant=self.tenant))[0]
        self.assertEqual(tabel._cellvalues[1][1:4], ["Best.", "Los", "Totaal"])
        self.assertEqual(tabel._colWidths[4], bouwer.CHECK_COL_SMAL)
        reader = PdfReader(BytesIO(generate_productielijst_pdf(ctx, self.tenant)))
        self.assertEqual(len(reader.pages), 1)

    def test_twee_dagen_zonder_punten_houden_besteld_voluit(self) -> None:
        ctx = _context({"Testbrood": [_dag(1, 2)] * 2})
        tabel = bouwer._story(ctx, (595.28, 841.89), load_colors(tenant=self.tenant))[0]
        self.assertEqual(tabel._cellvalues[1][1], "Besteld")

    def test_een_punt_bij_twee_dagen_blijft_staand(self) -> None:
        self.assertEqual(bouwer._indeling(self._dagen(2), ("Markt Teststad",))[:2], (True, 3))

    def test_een_punt_bij_drie_dagen_gaat_liggend(self) -> None:
        # "Teststad" past staand niet meer naast het vakje in de Totaal-cel.
        self.assertEqual(bouwer._indeling(self._dagen(3), ("Markt Teststad",))[:2], (False, 3))

    def test_twee_punten_bij_drie_dagen_gaat_liggend(self) -> None:
        punten = ("Markt Teststad", "Winkel Teststad")
        self.assertEqual(bouwer._indeling(self._dagen(3), punten)[:2], (False, 3))

    def test_twee_punten_een_week_minder_dagen_per_blad_en_koppen_passen(self) -> None:
        punten = ("Markt Teststad", "Winkel Teststad")
        staand, per_tabel, koppen = bouwer._indeling(self._dagen(7), punten)
        self.assertEqual(koppen, bouwer.VOLUIT)
        self.assertFalse(staand)
        self.assertLess(per_tabel, 7)
        self.assertTrue(bouwer._koppen_passen(841.89, per_tabel, punten))

    def test_dagen_gelijk_verdeeld_geen_dag_alleen(self) -> None:
        delen = bouwer._verdeel(self._dagen(7), 3, evenly=True)
        self.assertEqual([len(d) for d in delen], [3, 2, 2])
        self.assertEqual(
            [len(d) for d in bouwer._verdeel(self._dagen(7), 3, evenly=False)], [3, 3, 1]
        )

    def test_week_met_punten_verdeelt_over_bladen(self) -> None:
        ctx = _context({"Testbrood": [_dag(1, 0, Markt_Teststad=2, Winkel_Teststad=1)] * 7})
        reader = PdfReader(BytesIO(generate_productielijst_pdf(ctx, self.tenant)))
        self.assertGreater(len(reader.pages), 1)
        self.assertGreater(reader.pages[0].mediabox.width, reader.pages[0].mediabox.height)


class PuntKolomEchteDataTests(_InternBasis):
    def test_interne_bestelling_komt_in_de_puntkolom(self) -> None:
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Teststad", is_eigen_verkooppunt=True
        )
        self._bestel(ZATERDAG, 3)
        self._maak(ZATERDAG, 5)
        self._maak(ZATERDAG, 4, punt=winkel)

        ctx = get_production_context(self.tenant, ZATERDAG, ZATERDAG)
        tabel = bouwer._story(ctx, STAAND, load_colors(tenant=self.tenant))[0]
        rijen = _getallen(tabel, 2)

        self.assertEqual(
            rijen[1][1:], ["Besteld", "Los", "Markt Teststad", "Winkel Teststad", "Totaal"]
        )
        brood = next(r for r in rijen if r[0] == self.brood.name)
        self.assertEqual(brood[1:], ["3", "", "5", "4", "12"])
