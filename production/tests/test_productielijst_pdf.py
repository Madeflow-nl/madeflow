"""De productielijst-PDF: per dag een eigen kolom, alles op zo min mogelijk papier."""

from __future__ import annotations

import tempfile
from datetime import date, datetime, timedelta
from io import BytesIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image as PilImage
from pypdf import PdfReader

from branding.services_packbon import get_packbon_logo
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.pdf.shared import load_colors
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.pdfs import productielijst_pdf as bouwer
from production.pdfs import productielijst_pdf_kop as kop
from production.pdfs.productielijst_pdf import generate_productielijst_pdf
from site_settings.services import get_bakery_settings

START = date(2026, 11, 20)  # vrijdag


def _context(
    num_days: int, products: dict[str, list[tuple[int, int]]], category: str = "Brood"
) -> ProductionContext:
    """Context met per product een (besteld, winkel)-paar per dag."""
    days = [START + timedelta(days=i) for i in range(num_days)]
    day_totals = {day: TotalData() for day in days}
    grand = TotalData()
    rows: list[ProductData] = []
    for index, (name, quantities) in enumerate(products.items()):
        per_day: dict[date, DayQuantities] = {}
        product_total = TotalData()
        for day, (order, stock) in zip(days, quantities, strict=True):
            per_day[day] = DayQuantities(order_qty=order, stock_qty=stock, total=order + stock)
            for total in (product_total, day_totals[day], grand):
                total.order += order
                total.stock += stock
                total.total += order + stock
        rows.append(
            ProductData(
                product_id=index + 1,
                product_name=name,
                has_recipe=False,
                weight_grams=None,
                per_day=per_day,
                grand_total=product_total,
            )
        )
    categories = [
        CategoryData(
            name=category,
            display_order=0,
            products=rows,
            day_totals=day_totals,
            category_grand_total=grand,
        )
    ]
    return ProductionContext(
        days=days, categories=categories, day_totals=day_totals, grand_total=grand
    )


class ProductielijstPdfTests(MadeFlowTestCase):
    def _reader(self, ctx: ProductionContext) -> PdfReader:
        return PdfReader(BytesIO(generate_productielijst_pdf(ctx, self.tenant)))

    def _text(self, ctx: ProductionContext) -> str:
        return "\n".join(page.extract_text() for page in self._reader(ctx).pages)

    def test_titel_is_productielijst(self) -> None:
        text = self._text(_context(1, {"Desembrood": [(5, 0)]}))

        self.assertIn("Productielijst", text)
        self.assertNotIn("Bakmatrix", text)

    def test_tijdstip_van_de_stand_staat_bovenaan(self) -> None:
        """Het vel is een momentopname; de bakker ziet van wanneer."""
        with patch(
            "production.pdfs.productielijst_pdf.timezone.localtime",
            return_value=datetime(2026, 11, 19, 0, 0),
        ):
            text = self._text(_context(1, {"Desembrood": [(5, 0)]}))

        self.assertIn("stand van do 19 nov 00:00", text)

    def test_een_dag_toont_besteld_los_en_totaal(self) -> None:
        text = self._text(_context(1, {"Desembrood": [(17, 4)]}))

        for expected in ("Besteld", "Los", "Totaal", "17", "4", "21"):
            self.assertIn(expected, text)

    def test_twee_dagen_krijgen_elk_besteld_los_en_totaal(self) -> None:
        """Elke dag staat los op het vel met zijn eigen drie kolommen, niet opgeteld."""
        ctx = _context(2, {"Desembrood": [(20, 3), (37, 5)]})

        text = self._text(ctx)

        self.assertIn("vrijdag 20 november", text)
        self.assertIn("zaterdag 21 november", text)
        self.assertEqual(text.count("Besteld"), 2)
        self.assertEqual(text.count("Los"), 2)
        for aantal in ("20", "3", "23", "37", "5", "42"):
            self.assertIn(aantal, text)
        # De dagen worden niet bij elkaar opgeteld.
        self.assertNotIn("65", text)

    def test_lange_dagnaam_staat_voluit_boven_zijn_kolommen(self) -> None:
        """Woensdag is de langste dagnaam; hij mag niet in het buurblok lopen."""
        products = {"Desembrood": [(1, 0)] * 7}

        ctx = _context(7, products)
        ctx.days = ctx.days[5:]  # woensdag 25 en donderdag 26 november

        text = self._text(ctx)

        self.assertIn("woensdag 25 november", text)
        self.assertIn("donderdag 26 november", text)

    def test_categorie_staat_als_kopje_boven_de_producten(self) -> None:
        text = self._text(_context(2, {"Krentenbol": [(6, 0), (8, 0)]}, category="Klein brood"))

        self.assertLess(text.index("Klein brood"), text.index("Krentenbol"))

    def test_product_zonder_aantal_in_de_periode_staat_er_niet_op(self) -> None:
        ctx = _context(2, {"Desembrood": [(5, 0), (0, 0)], "Roggebrood": [(0, 0), (0, 0)]})

        text = self._text(ctx)

        self.assertIn("Desembrood", text)
        self.assertNotIn("Roggebrood", text)

    def test_lege_periode_geeft_een_melding(self) -> None:
        text = self._text(_context(2, {"Desembrood": [(0, 0), (0, 0)]}))

        self.assertIn("Geen productie voor deze periode.", text)

    def test_twee_dagen_met_veel_producten_passen_op_een_staand_vel(self) -> None:
        products = {f"Product {i}": [(i + 1, 2)] * 2 for i in range(45)}

        reader = self._reader(_context(2, products))

        self.assertEqual(len(reader.pages), 1)
        box = reader.pages[0].mediabox
        self.assertLess(box.width, box.height)

    def test_een_tot_drie_dagen_staand_op_een_blad(self) -> None:
        for dagen in (1, 2, 3):
            with self.subTest(dagen=dagen):
                reader = self._reader(_context(dagen, {"Desembrood": [(5, 1)] * dagen}))

                self.assertEqual(len(reader.pages), 1)
                box = reader.pages[0].mediabox
                self.assertLess(box.width, box.height)

    def test_vier_dagen_of_meer_liggend_met_alle_dagen_op_een_blad(self) -> None:
        """Een week staat naast elkaar op één liggend blad, niet verdeeld over twee."""
        for dagen in (4, 5, 7):
            with self.subTest(dagen=dagen):
                ctx = _context(dagen, {"Desembrood": [(i + 1, 0) for i in range(dagen)]})

                reader = self._reader(ctx)

                self.assertEqual(len(reader.pages), 1)
                box = reader.pages[0].mediabox
                self.assertGreater(box.width, box.height)
                text = reader.pages[0].extract_text()
                for dag in ctx.days:
                    self.assertIn(f"{dag.day} nov", text)
                # Bij een hele week staat er "Best." (productowner 19 dec, "5b"); de kop telt per dag.
                kop = "Besteld" if dagen < 7 else "Best."
                self.assertEqual(text.count(kop), dagen)

    def test_te_veel_regels_lopen_door_op_een_tweede_blad_met_kop(self) -> None:
        """Boven de grens krimpt de letter niet verder dan 8 punten; de tabel loopt door."""
        products = {f"Product {i}": [(i + 1, 2)] * 7 for i in range(60)}
        ctx = _context(7, products)

        reader = self._reader(ctx)

        self.assertEqual(len(reader.pages), 2)
        for nummer, page in enumerate(reader.pages, start=1):
            text = page.extract_text()
            self.assertIn(self.tenant.name, text)
            self.assertIn(f"Blad {nummer} van 2", text)
            self.assertEqual(text.count("Best."), 7)
        self.assertIn("Product 59", reader.pages[1].extract_text())

    def test_letter_zakt_niet_onder_acht_punten(self) -> None:
        namen = [f"Product {i}" for i in range(200)]

        trede = bouwer._pick_step(namen, 2, 62 * 2.83, 10 * 2.83, 595.0)

        self.assertEqual(trede.font_size, 8)
        self.assertEqual(min(s.font_size for s in bouwer._LADDER), 8)

    def test_productnaam_van_veertig_tekens_breekt_op_twee_regels_en_blijft_heel(self) -> None:
        naam = "Meergranenbrood met geroosterde zaden en pitten"
        ctx = _context(7, {naam: [(3, 0)] * 7})

        story = bouwer._story(ctx, (841.89, 595.28), load_colors(tenant=self.tenant))
        cel = story[0]._cellvalues[bouwer.HEADER_ROWS + 1][bouwer.NAME_COL]

        self.assertGreaterEqual(len(naam), 40)
        self.assertEqual(cel.count("\n"), 1)
        self.assertEqual(cel.replace("\n", " "), naam)
        self.assertIn(naam, " ".join(self._text(ctx).split()))

    def test_afvinkvakje_per_dag_in_eigen_kolom_naast_totaal(self) -> None:
        """Per dag na Totaal een vakjeskolom (met een lijn ertussen); geen vakje bij een
        lege dag, de kop, een categorie of de totaalrij."""
        ctx = _context(2, {"Desembrood": [(5, 0), (0, 0)], "Roggebrood": [(2, 1)] * 2})

        story = bouwer._story(ctx, (595.28, 841.89), load_colors(tenant=self.tenant))
        rijen = story[0]._cellvalues
        eerste = bouwer.FIRST_NUMBER_COL
        totaal, vakje = [eerste + 2, eerste + 6], [eerste + 3, eerste + 7]

        def soort(cel: object) -> str:
            return type(cel).__name__

        self.assertEqual([rijen[3][k] for k in totaal], ["5", ""])
        self.assertEqual([soort(rijen[3][k]) for k in vakje], ["_Vakje", "str"])
        self.assertEqual([soort(rijen[4][k]) for k in vakje], ["_Vakje", "_Vakje"])
        for rij in (rijen[0], rijen[1], rijen[2], rijen[-1]):
            self.assertNotIn("_Vakje", [soort(c) for c in rij])
        self.assertEqual(story[0]._colWidths[vakje[0]], bouwer.CHECK_COL)

    def test_gewone_productnaam_blijft_heel_bij_drie_dagen(self) -> None:
        """De letter krimpt liever dan dat een naam wordt afgekapt."""
        naam = "Zuurdesem meergranen 800g"

        text = self._text(_context(3, {naam: [(3, 0)] * 3}))

        self.assertIn(naam, text)

    def test_lange_productnaam_breekt_het_vel_niet(self) -> None:
        naam = "Zuurdesem meergranenbrood met geroosterde zaden en pitten extra groot 1200g"

        reader = self._reader(_context(3, {naam: [(3, 0)] * 3}))

        self.assertEqual(len(reader.pages), 1)
        self.assertIn("Zuurdesem meergranenbrood", reader.pages[0].extract_text())


def _png() -> bytes:
    buffer = BytesIO()
    PilImage.new("RGB", (120, 40), (204, 188, 131)).save(buffer, format="PNG")
    return buffer.getvalue()


class ProductielijstKopVoetTests(TwoTenantTestCase):
    """Kop met logo en naam, voet met bladnummer, op elk blad."""

    def setUp(self) -> None:
        super().setUp()
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        override = override_settings(MEDIA_ROOT=media.name)
        override.enable()
        self.addCleanup(override.disable)

    def _zet_logo(self, tenant: Tenant, inhoud: bytes) -> None:
        settings = get_bakery_settings(tenant)
        settings.logo = SimpleUploadedFile("logo.png", inhoud, content_type="image/png")
        settings.save()

    def _reader(self, ctx: ProductionContext, tenant: Tenant | None = None) -> PdfReader:
        return PdfReader(BytesIO(generate_productielijst_pdf(ctx, tenant or self.tenant)))

    def _week(self) -> ProductionContext:
        """Negen dagen: meer dan de week die op één blad staat, dus twee bladen."""
        return _context(9, {"Desembrood": [(i + 1, 0) for i in range(9)]})

    def test_naam_periode_en_stand_staan_op_elk_blad(self) -> None:
        reader = self._reader(self._week())

        self.assertEqual(len(reader.pages), 2)
        for page in reader.pages:
            text = page.extract_text()
            self.assertIn(self.tenant.name, text)
            self.assertIn("vrijdag 20 november t/m zaterdag 28 november 2026", text)
            self.assertIn("stand van", text)

    def test_voet_telt_de_bladen(self) -> None:
        reader = self._reader(self._week())

        self.assertIn("Blad 1 van 2", reader.pages[0].extract_text())
        self.assertIn("Blad 2 van 2", reader.pages[1].extract_text())

    def test_een_blad_heeft_ook_een_bladnummer(self) -> None:
        reader = self._reader(_context(1, {"Desembrood": [(5, 0)]}))

        self.assertEqual(len(reader.pages), 1)
        self.assertIn("Blad 1 van 1", reader.pages[0].extract_text())

    def test_met_logo_staat_er_een_afbeelding_op_elk_blad(self) -> None:
        self._zet_logo(self.tenant, _png())

        reader = self._reader(self._week())

        for page in reader.pages:
            self.assertEqual(len(page.images), 1)

    def test_zonder_logo_alleen_de_naam(self) -> None:
        reader = self._reader(_context(1, {"Desembrood": [(5, 0)]}))

        self.assertEqual(len(reader.pages[0].images), 0)
        self.assertIn(self.tenant.name, reader.pages[0].extract_text())

    def test_kapot_logo_geeft_een_blad_zonder_logo(self) -> None:
        self._zet_logo(self.tenant, b"dit is geen plaatje")

        reader = self._reader(_context(1, {"Desembrood": [(5, 0)]}))

        self.assertEqual(len(reader.pages[0].images), 0)
        self.assertIn(self.tenant.name, reader.pages[0].extract_text())

    def test_logo_van_een_andere_bakkerij_komt_niet_op_het_blad(self) -> None:
        self._zet_logo(self.other_tenant, _png())
        ctx = _context(1, {"Desembrood": [(5, 0)]})

        eigen = self._reader(ctx)
        ander = self._reader(ctx, self.other_tenant)

        self.assertEqual(len(eigen.pages[0].images), 0)
        self.assertNotIn(self.other_tenant.name, eigen.pages[0].extract_text())
        self.assertEqual(len(ander.pages[0].images), 1)

    def test_logo_wordt_een_keer_geladen_per_pdf(self) -> None:
        self._zet_logo(self.tenant, _png())

        with patch.object(kop, "get_packbon_logo", wraps=get_packbon_logo) as laden:
            reader = self._reader(self._week())

        self.assertEqual(len(reader.pages), 2)
        laden.assert_called_once_with(self.tenant)

    def test_lege_periode_geeft_een_blad_met_kop_en_voet(self) -> None:
        reader = self._reader(_context(2, {"Desembrood": [(0, 0), (0, 0)]}))

        self.assertEqual(len(reader.pages), 1)
        text = reader.pages[0].extract_text()
        self.assertIn(self.tenant.name, text)
        self.assertIn("stand van", text)
        self.assertIn("Geen productie voor deze periode.", text)
        self.assertIn("Blad 1 van 1", text)


class ProductielijstVandaagTests(FrozenTimeMixin, MadeFlowTestCase):
    """De dag waarop geprint wordt valt op; de klok staat stil op zaterdag 21 november."""

    FIXED_NOW = datetime(2026, 11, 21, 12, 0, 0)

    def _text(self, ctx: ProductionContext) -> str:
        reader = PdfReader(BytesIO(generate_productielijst_pdf(ctx, self.tenant)))
        return "\n".join(page.extract_text() for page in reader.pages)

    def test_vandaag_in_de_periode_is_gemarkeerd(self) -> None:
        ctx = _context(3, {"Desembrood": [(5, 0)] * 3})
        kleuren = load_colors(tenant=self.tenant)

        self.assertEqual(bouwer._today_index(ctx.days), 1)
        tabel = bouwer._story(ctx, (595.28, 841.89), kleuren)[0]
        # Dag twee begint na de naam en de drie kolommen plus het vakje van dag een.
        self.assertIn(("BACKGROUND", (5, 0), (8, 0), kleuren.accent), tabel._bkgrndcmds)
        self.assertIn("za 21 nov · vandaag", self._text(ctx))

    def test_markering_is_niet_alleen_kleur(self) -> None:
        """Voor een zwart-witprinter: ook een lijn om de dag."""
        opdrachten = bouwer._today_commands(1, 9.0, load_colors(tenant=self.tenant))

        self.assertIn("BOX", [opdracht[0] for opdracht in opdrachten])

    def test_vandaag_past_ook_in_de_smalle_weekkolom(self) -> None:
        ctx = _context(7, {"Desembrood": [(5, 0)] * 7})

        self.assertIn("za 21 nov · vandaag", self._text(ctx))

    def test_vandaag_buiten_de_periode_geen_markering(self) -> None:
        ctx = _context(1, {"Desembrood": [(5, 0)]})  # alleen vrijdag 20 november
        kleuren = load_colors(tenant=self.tenant)

        self.assertIsNone(bouwer._today_index(ctx.days))
        tabel = bouwer._story(ctx, (595.28, 841.89), kleuren)[0]
        self.assertNotIn(kleuren.accent, [opdracht[3] for opdracht in tabel._bkgrndcmds])
        self.assertNotIn("vandaag", self._text(ctx))
