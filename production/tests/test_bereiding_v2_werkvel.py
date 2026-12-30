"""Tests voor de werkvel-tabellen: kolomkop, maatvoering en kleurgebruik."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from orders.pdf.shared import load_colors
from production.dataclasses import (
    DagkaartContext,
    DagkaartIngredient,
    DagkaartIngredientGroup,
    DagkaartSummary,
    FamilyProduct,
    FamilySection,
    FamilySectionIngredient,
    ProductFamily,
)
from production.pdfs import bereiding_v2_werkvel
from production.pdfs.bereiding_v2_werkvel import (
    family_table,
    generate_werkvel_pdf,
    loose_table,
    product_caption,
)
from production.pdfs.bereiding_v2_werkvel_header import build_totals_strip
from production.pdfs.bereiding_v2_werkvel_styles import build_styles, ladder


def _product(
    name: str,
    quantity: int,
    weight_g: int,
    dough_weight_g: int,
    *,
    portion_weight_g: int | None = None,
    batch_count: int | None = None,
) -> FamilyProduct:
    return FamilyProduct(
        product_id=1,
        product_name=name,
        short_name=name[:8],
        quantity=quantity,
        weight_g=weight_g,
        dough_weight_g=dough_weight_g,
        portion_weight_g=portion_weight_g,
        batch_count=batch_count,
    )


def _section(label: str, n_products: int) -> FamilySection:
    return FamilySection(
        label=label,
        role="hoofddeeg",
        prep_notes="",
        child_refs=[],
        ingredients=[
            FamilySectionIngredient(
                name="Tarwebloem",
                weights_per_product=[Decimal("1000")] * n_products,
                total=Decimal("1000") * n_products,
            )
        ],
        subtotal_per_product=[Decimal("1000")] * n_products,
    )


def _family(label: str, products: list[FamilyProduct]) -> ProductFamily:
    return ProductFamily(
        label=label,
        basis_recipe_name=label,
        products=products,
        sections=[_section(label, len(products))],
    )


def _texts(rows: list[list[object]]) -> list[str]:
    """Alle cel-tekst als platte strings, Paragraph of niet."""
    out: list[str] = []
    for row in rows:
        for cell in row:
            for item in cell if isinstance(cell, list) else [cell]:
                out.append(getattr(item, "text", str(item)))
    return out


class ProductCaptionTests(MadeFlowTestCase):
    """De kolomkop rekent het portiegewicht voor de bakker uit."""

    def test_caption_shows_quantity_weight_and_portion(self) -> None:
        product = _product("Zondagsbrood", quantity=21, weight_g=400, dough_weight_g=9702)

        self.assertEqual(product_caption(product), "21 × 400g gebakken · afwegen 462g")

    def test_quantity_zero_does_not_divide_by_zero(self) -> None:
        product = _product("Spookbrood", quantity=0, weight_g=500, dough_weight_g=578)

        self.assertEqual(product_caption(product), "0 × 500g gebakken · afwegen 578g")

    def test_batch_caption_uses_correct_singular_and_plural(self) -> None:
        one = _product("Boterkoek", 42, 143, 6000, portion_weight_g=143, batch_count=1)
        two = _product("Boterkoek", 43, 143, 12000, portion_weight_g=143, batch_count=2)

        self.assertEqual(product_caption(one), "42 × 143g gebakken · afwegen 143g · 1 batch")
        self.assertEqual(product_caption(two), "43 × 143g gebakken · afwegen 143g · 2 batches")

    def test_caption_does_not_round_grams_away(self) -> None:
        # Klikproef 11 dec, punt 9: KG Busbrood A stond als '1,06kg · afwegen 1,25kg'.
        product = _product("KG Busbrood A", 1, 1063, 1251, portion_weight_g=1251)

        self.assertEqual(product_caption(product), "1 × 1063g gebakken · afwegen 1251g")

    def test_caption_keeps_kilos_when_nothing_is_rounded(self) -> None:
        product = _product("Groot brood", 2, 1250, 3000, portion_weight_g=1500)

        self.assertEqual(product_caption(product), "2 × 1,25kg gebakken · afwegen 1,5kg")

    def test_invalid_batch_count_does_not_get_a_label(self) -> None:
        product = _product("Boterkoek", 43, 143, 12000, portion_weight_g=143, batch_count=0)

        self.assertEqual(product_caption(product), "43 × 143g gebakken · afwegen 143g")


class FamilyTableTests(MadeFlowTestCase):
    """Familietabel: kolommen, breedtes en regelafstand."""

    def setUp(self) -> None:
        super().setUp()
        self.colors = load_colors(tenant=self.tenant)
        self.trede = ladder()[0]
        self.styles = build_styles(self.colors, self.trede)

    def test_header_row_carries_the_portion_weight(self) -> None:
        family = _family("Zondag", [_product("Zondagsbrood", 21, 400, 9702)])

        table, _ = family_table(family, self.colors, self.styles, self.trede)

        self.assertIn("21 × 400g gebakken · afwegen 462g", _texts(table._cellvalues))

    def test_width_is_label_plus_total_plus_a_column_per_product(self) -> None:
        family = _family("Zondag", [_product(f"P{n}", 6, 500, 3000) for n in range(3)])

        _, width = family_table(family, self.colors, self.styles, self.trede)

        expected = self.trede.label_w + self.trede.total_w + 3 * self.trede.product_w
        self.assertAlmostEqual(width, expected)

    def test_smaller_body_gives_a_narrower_table(self) -> None:
        family = _family("Zondag", [_product(f"P{n}", 6, 500, 3000) for n in range(4)])
        krap = ladder()[-1]

        _, wide = family_table(family, self.colors, self.styles, self.trede)
        _, narrow = family_table(family, self.colors, build_styles(self.colors, krap), krap)

        self.assertLess(narrow, wide)

    def test_rows_are_not_stuck_on_reportlabs_twelve_point_leading(self) -> None:
        """Zonder expliciete LEADING blijft elke rij 12pt hoog, ook op 5,5pt letter."""
        family = _family("Zondag", [_product("Zondagsbrood", 21, 400, 9702)])
        krap = ladder()[-1]

        table, _ = family_table(family, self.colors, build_styles(self.colors, krap), krap)
        _, height = table.wrap(2000, 2000)

        self.assertLess(height, 12 * len(table._cellvalues))

    def test_a_tighter_rung_gives_a_lower_table(self) -> None:
        family = _family("Zondag", [_product("Zondagsbrood", 21, 400, 9702)])
        krap = ladder()[-1]

        ruim_table, _ = family_table(family, self.colors, self.styles, self.trede)
        krap_table, _ = family_table(family, self.colors, build_styles(self.colors, krap), krap)

        self.assertLess(krap_table.wrap(2000, 2000)[1], ruim_table.wrap(2000, 2000)[1])

    def test_empty_family_does_not_crash(self) -> None:
        family = ProductFamily(label="Leeg", basis_recipe_name="", products=[], sections=[])

        table, width = family_table(family, self.colors, self.styles, self.trede)

        self.assertIsNotNone(table)
        self.assertGreater(width, 0)


class LooseTableTests(MadeFlowTestCase):
    """Los recept: twee kolommen met naam en portie in de titel."""

    def setUp(self) -> None:
        super().setUp()
        self.colors = load_colors(tenant=self.tenant)
        self.trede = ladder()[0]
        self.styles = build_styles(self.colors, self.trede)

    def test_title_names_the_product_and_its_portion(self) -> None:
        family = _family("Boterkoek", [_product("Boterkoek", 20, 143, 2860)])

        table, _ = loose_table(family, self.colors, self.styles, self.trede)

        texts = _texts(table._cellvalues)
        self.assertIn("Boterkoek", texts)
        self.assertIn("20 × 143g gebakken · afwegen 143g", texts)

    def test_width_matches_the_rung(self) -> None:
        family = _family("Boterkoek", [_product("Boterkoek", 20, 143, 2860)])

        _, width = loose_table(family, self.colors, self.styles, self.trede)

        self.assertAlmostEqual(width, self.trede.loose_w)

    def test_family_without_products_falls_back_to_its_label(self) -> None:
        family = ProductFamily(
            label="Naamloos", basis_recipe_name="", products=[], sections=[_section("Deeg", 1)]
        )

        table, _ = loose_table(family, self.colors, self.styles, self.trede)

        self.assertIn("Naamloos", _texts(table._cellvalues))


class WerkvelSourceTests(MadeFlowTestCase):
    """Kleuren horen uit de tenant-branding te komen, niet uit de code."""

    def test_no_hex_literal_in_the_werkvel_module(self) -> None:
        source = Path(str(bereiding_v2_werkvel.__file__)).read_text()

        self.assertIsNone(re.search(r"#[0-9a-fA-F]{6}\b", source))


def _dagkaart(
    families: list[ProductFamily],
    date_from: date = date(2026, 8, 29),
    date_to: date = date(2026, 8, 30),
) -> DagkaartContext:
    """Minimale context: het werkvel gebruikt hiervan de kop en de totalen."""
    products = [p for family in families for p in family.products]
    return DagkaartContext(
        date_from=date_from,
        date_to=date_to,
        bakery_name="De Korenschoof",
        summary=DagkaartSummary(
            product_count=len(products),
            total_pieces=sum(p.quantity for p in products),
            total_dough_kg=Decimal(sum(p.dough_weight_g for p in products)) / 1000,
            preparation_count=len(families),
        ),
        products=[],
        ingredient_groups=[
            DagkaartIngredientGroup(
                category="bloem",
                ingredients=[
                    DagkaartIngredient(name="Tarwebloem", total_g=Decimal("36900"), breakdown=[])
                ],
            )
        ],
        process_clusters=[],
    )


class WerkvelPdfTests(MadeFlowTestCase):
    """De PDF als geheel: kop, inhoud en het aantal vellen."""

    def setUp(self) -> None:
        super().setUp()
        self.families = [
            _family("WV-Zondag", [_product(f"WV-Brood{n}", 6, 500, 3000) for n in range(3)]),
            _family("WV-Boterkoek", [_product("WV-Boterkoek", 20, 143, 2860)]),
        ]

    def _text(self, pdf: bytes) -> str:
        reader = PdfReader(BytesIO(pdf))
        return "\n".join(page.extract_text() for page in reader.pages)

    def _normalized(self, pdf: bytes) -> str:
        return "".join(self._text(pdf).split()).upper()

    def test_pdf_starts_with_pdf_magic_bytes(self) -> None:
        result = generate_werkvel_pdf(_dagkaart(self.families), self.families, self.tenant)

        self.assertTrue(result.pdf.startswith(b"%PDF-"))
        self.assertGreater(len(result.pdf), 1000)

    def test_versiewissel_staat_bovenaan_het_werkvel(self) -> None:
        """Receptversies (ADR-0023): de bakker ziet op het vel dat er niet met de geplande
        versie gerekend is."""
        dag_ctx = _dagkaart(self.families)
        dag_ctx.versiewissels = ["WV-Zondag: nieuwe receptversie vanaf 28-11-2026."]

        result = generate_werkvel_pdf(dag_ctx, self.families, self.tenant)

        self.assertIn("NIEUWERECEPTVERSIEVANAF28-11-2026", self._normalized(result.pdf))

    def test_sheet_names_itself_the_families_and_their_subtotals(self) -> None:
        result = generate_werkvel_pdf(_dagkaart(self.families), self.families, self.tenant)

        text = self._normalized(result.pdf)
        self.assertIn("WERKVEL", text)
        self.assertIn("WV-ZONDAG", text)
        self.assertIn("SUBTOTAAL", text)

    def test_small_assortment_fits_on_one_page(self) -> None:
        result = generate_werkvel_pdf(_dagkaart(self.families), self.families, self.tenant)

        self.assertEqual(result.pages, 1)

    def test_ladder_picks_the_largest_size_that_fits(self) -> None:
        """Een klein assortiment hoeft niet klein gezet te worden."""
        result = generate_werkvel_pdf(_dagkaart(self.families), self.families, self.tenant)

        self.assertEqual(result.trede.body, ladder()[0].body)

    def test_date_is_dutch(self) -> None:
        """De kop staat gespatieerd op het vel, dus normaliseren voor de assert."""
        result = generate_werkvel_pdf(_dagkaart(self.families), self.families, self.tenant)

        text = self._normalized(result.pdf)
        self.assertIn("29T/M30AUGUSTUS2026", text)
        self.assertNotIn("AUGUST2026", text)

    def test_totals_strip_shows_the_category_total(self) -> None:
        result = generate_werkvel_pdf(_dagkaart(self.families), self.families, self.tenant)

        self.assertIn("BLOEM/MEEL", self._normalized(result.pdf))

    def test_batch_pdf_contains_compact_caption_and_planned_weight(self) -> None:
        product = _product(
            "WV-Boterkoek",
            43,
            143,
            12000,
            portion_weight_g=143,
            batch_count=2,
        )
        section = FamilySection(
            label="Boterkoek",
            role="hoofddeeg",
            prep_notes="",
            child_refs=[],
            ingredients=[
                FamilySectionIngredient(
                    name="Tarwebloem",
                    weights_per_product=[Decimal("12000")],
                    total=Decimal("12000"),
                )
            ],
            subtotal_per_product=[Decimal("12000")],
        )
        family = ProductFamily("WV-Boterkoek", "", [product], [section])

        result = generate_werkvel_pdf(_dagkaart([family]), [family], self.tenant)

        text = self._normalized(result.pdf)
        self.assertIn("43×143GGEBAKKEN·AFWEGEN143G·2BATCHES", text)
        self.assertIn("12,0KG", text)
        self.assertNotIn("84STUKS", text)
        self.assertNotIn("41OVER", text)

    def test_oversized_family_gets_its_own_splittable_page(self) -> None:
        """Een familie hoger dan het vel mag niet in een LayoutError eindigen."""
        section = FamilySection(
            label="Reuzendeeg",
            role="hoofddeeg",
            prep_notes="",
            child_refs=[],
            ingredients=[
                FamilySectionIngredient(
                    name=f"Ingredient {n}",
                    weights_per_product=[Decimal("100")],
                    total=Decimal("100"),
                )
                for n in range(60)
            ],
            subtotal_per_product=[Decimal("6000")],
        )
        family = ProductFamily(
            label="WV-Reus",
            basis_recipe_name="WV-Reus",
            products=[_product("WV-Reus", 6, 500, 3000), _product("WV-Reus2", 6, 500, 3000)],
            sections=[section] * 3,
        )

        result = generate_werkvel_pdf(_dagkaart([family]), [family], self.tenant)

        self.assertGreaterEqual(result.pages, 1)
        self.assertIn("WV-REUS", self._normalized(result.pdf))

    def test_empty_families_still_renders_the_header(self) -> None:
        result = generate_werkvel_pdf(_dagkaart([]), [], self.tenant)

        self.assertTrue(result.pdf.startswith(b"%PDF-"))
        self.assertIn("WERKVEL", self._normalized(result.pdf))

    def test_tenant_without_a_logo_does_not_crash(self) -> None:
        """De testtenant heeft geen logo; de kop valt dan terug op twee kolommen."""
        result = generate_werkvel_pdf(_dagkaart(self.families), self.families, self.tenant)

        self.assertTrue(result.pdf.startswith(b"%PDF-"))


class WerkvelLadderTests(MadeFlowTestCase):
    """De ladder moet doorzoeken waar hij eerst opgaf."""

    def _wide_family(self, n_products: int) -> ProductFamily:
        section = FamilySection(
            label="Hoofddeeg",
            role="hoofddeeg",
            prep_notes="",
            child_refs=[],
            ingredients=[
                FamilySectionIngredient(
                    name="Tarwebloem",
                    weights_per_product=[Decimal("1000")] * n_products,
                    total=Decimal("1000") * n_products,
                )
            ],
            subtotal_per_product=[Decimal("1000")] * n_products,
        )
        return ProductFamily(
            label="WV-Breed",
            basis_recipe_name="WV-Breed",
            products=[_product(f"WV-P{n}", 6, 500, 3000) for n in range(n_products)],
            sections=[section],
        )

    def _tall_family(self, n_ingredients: int) -> ProductFamily:
        section = FamilySection(
            label="Hoofddeeg",
            role="hoofddeeg",
            prep_notes="",
            child_refs=[],
            ingredients=[
                FamilySectionIngredient(
                    name=f"Ingredient {n}",
                    weights_per_product=[Decimal("100"), Decimal("100")],
                    total=Decimal("200"),
                )
                for n in range(n_ingredients)
            ],
            subtotal_per_product=[Decimal("1000"), Decimal("1000")],
        )
        return ProductFamily(
            label="WV-Hoog",
            basis_recipe_name="WV-Hoog",
            products=[_product("WV-A", 6, 500, 3000), _product("WV-B", 6, 500, 3000)],
            sections=[section],
        )

    def test_family_too_wide_on_the_first_rung_drops_to_a_tighter_one(self) -> None:
        """Tien kolommen passen niet op 8pt, wel op 5,5pt; dat is geen fout."""
        family = self._wide_family(10)

        result = generate_werkvel_pdf(_dagkaart([family]), [family], self.tenant)

        self.assertLess(result.trede.body, ladder()[0].body)
        # Alle tien kolommen staan er; er is niets afgeknipt.
        self.assertIn("WV-P9", self._text(result.pdf))

    def test_family_too_wide_on_every_rung_still_raises(self) -> None:
        """De grens verdwijnt niet, hij schuift alleen op naar de krapste trede."""
        family = self._wide_family(40)

        with self.assertRaises(ValueError):
            generate_werkvel_pdf(_dagkaart([family]), [family], self.tenant)

    def test_a_tall_family_makes_the_ladder_keep_looking(self) -> None:
        """Een blok dat over twee vellen zou splitsen telt niet als passend."""
        family = self._tall_family(45)

        result = generate_werkvel_pdf(_dagkaart([family]), [family], self.tenant)

        self.assertEqual(result.pages, 1)
        self.assertLess(result.trede.body, ladder()[0].body)

    def _text(self, pdf: bytes) -> str:
        reader = PdfReader(BytesIO(pdf))
        return "\n".join(page.extract_text() for page in reader.pages)

    def test_every_later_sheet_says_where_it_belongs(self) -> None:
        """Een los vel zonder datum naast de mengkuip is een vel dat je niet vertrouwt."""
        families = [self._tall_family(30) for _ in range(4)]

        result = generate_werkvel_pdf(_dagkaart(families), families, self.tenant)

        reader = PdfReader(BytesIO(result.pdf))
        self.assertGreater(len(reader.pages), 1)
        for number, page in enumerate(reader.pages[1:], start=2):
            with self.subTest(vel=number):
                text = "".join(page.extract_text().split()).upper()
                self.assertIn("WERKVEL", text)
                self.assertIn("AUGUSTUS", text)
                self.assertIn(f"VEL{number}", text)


class TotalsStripHeadTests(MadeFlowTestCase):
    """Klikproef 11 dec, punt 13 (Ruben 15): de categoriekop in de strook blijft op één regel."""

    def _groups(self) -> list[DagkaartIngredientGroup]:
        def group(category: str, items: list[tuple[str, str]]) -> DagkaartIngredientGroup:
            return DagkaartIngredientGroup(
                category=category,
                ingredients=[
                    DagkaartIngredient(name=name, total_g=Decimal(g), breakdown=[])
                    for name, g in items
                ],
            )

        overig = [
            ("Desemcultuur", "818"),
            ("Eigeel", "333"),
            ("Lijnzaad", "1160"),
            ("Pecannoten", "10100"),
            ("Pompoenpit", "1140"),
            ("Rietsuiker", "3330"),
            ("Rozijnen", "5570"),
            ("Zeezout", "3870"),
            ("Zonnebloempit", "2300"),
            ("spelt (gekiemd)", "61"),
            ("walnoot", "1020"),
        ]
        return [
            group(
                "bloem",
                [
                    ("Roggemeel", "174"),
                    ("Speltbloem", "275"),
                    ("Speltbloem CDM", "10000"),
                    ("Speltmeel", "31000"),
                    ("Tarwebloem", "158600"),
                    ("Tarwemeel", "25800"),
                ],
            ),
            group("vloeistof", [("Water", "157800")]),
            group("vet", [("Roomboter", "4160")]),
            group("zout", [("Zout", "161")]),
            group("gist_desem", [("Gist", "747")]),
            group("overig", overig),
        ]

    def test_every_category_head_fits_on_one_line(self) -> None:
        dag_ctx = _dagkaart([])
        dag_ctx.ingredient_groups = self._groups()
        c = load_colors(self.tenant)
        for trede in ladder():
            s = build_styles(c, trede)
            strip = build_totals_strip(dag_ctx, c, s)
            assert strip is not None
            cells = strip._cellvalues[0][1:]
            for width, cell in zip(strip._colWidths[1:], cells, strict=True):
                head = cell[0]
                head.wrap(width - 24, 1000)
                self.assertEqual(
                    len(head.blPara.lines), 1, f"{head.text[:40]} breekt bij trede {trede.body}"
                )
