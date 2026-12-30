"""Tests voor de rij-builder van een familieblok.

Hier zitten de invarianten die de bakker aan de weegschaal overeind houden:
vaste kolommen (ook een product zonder waarde houdt zijn plek), de volgorde
sectie, voorbereiding, ingredienten, subtotaal, afwerking, en het totaal in de
linkerkolom. Ze zijn losgekoppeld van welke renderer ze tekent.

`SimpleTestCase`: de rij-builder raakt geen database. Hij krijgt dataclasses en
tekststijlen mee en geeft rijen terug.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase
from reportlab.lib.styles import ParagraphStyle

from production.dataclasses import (
    ChildReference,
    FamilyProduct,
    FamilySection,
    FamilySectionIngredient,
    ProductFamily,
)
from production.pdfs.bereiding_v2_rows import build_family_rows, spaced

STYLE_KEYS = ("col_l", "col_r", "pn", "pq", "sec", "ref", "ing", "sub")


def _styles() -> dict[str, ParagraphStyle]:
    return {key: ParagraphStyle(key) for key in STYLE_KEYS}


def _product(name: str) -> FamilyProduct:
    return FamilyProduct(
        product_id=abs(hash(name)) % 10_000,
        product_name=name,
        short_name=name[:8],
        quantity=6,
        weight_g=500,
        dough_weight_g=3000,
    )


def _text(cell: object) -> str:
    """Cel-tekst, of het nu een Paragraph of een kale string is."""
    return str(getattr(cell, "text", cell))


class BuildFamilyRowsTests(SimpleTestCase):
    """Vorm en volgorde van de rijen."""

    def _family(self, sections: list[FamilySection], names: list[str]) -> ProductFamily:
        return ProductFamily(
            label="Zondag",
            basis_recipe_name="Zondag",
            products=[_product(name) for name in names],
            sections=sections,
        )

    def _section(
        self,
        label: str,
        ingredients: list[FamilySectionIngredient],
        subtotals: list[Decimal],
        child_refs: list[ChildReference] | None = None,
        prep_notes: str = "",
    ) -> FamilySection:
        return FamilySection(
            label=label,
            role="hoofddeeg",
            prep_notes=prep_notes,
            ingredients=ingredients,
            child_refs=child_refs or [],
            subtotal_per_product=subtotals,
        )

    def test_first_two_rows_are_the_product_header_and_the_quantities(self) -> None:
        family = self._family(
            [self._section("Deeg", [], [Decimal("0"), Decimal("0")])], ["Brood A", "Brood B"]
        )

        rows, row_types = build_family_rows(family, _styles())

        self.assertEqual(row_types[:2], ["header", "qty"])
        self.assertEqual([_text(cell) for cell in rows[0][2:]], ["Brood A", "Brood B"])
        self.assertEqual([_text(cell) for cell in rows[1][2:]], ["6 × 500g", "6 × 500g"])

    def test_row_types_follow_section_refs_ingredients_subtotal_finish(self) -> None:
        section = self._section(
            "Hoofddeeg",
            [
                FamilySectionIngredient(
                    name="Tarwebloem", weights_per_product=[Decimal("1000")], total=Decimal("1000")
                )
            ],
            [Decimal("1000")],
            child_refs=[
                ChildReference(
                    label="Voordeeg",
                    weights=[Decimal("200")],
                    total=Decimal("200"),
                    role="voorbereiding",
                ),
                ChildReference(
                    label="Glazuur", weights=[Decimal("50")], total=Decimal("50"), role="afwerking"
                ),
            ],
        )
        family = self._family([section], ["Brood A"])

        _, row_types = build_family_rows(family, _styles())

        self.assertEqual(row_types, ["header", "qty", "section", "ref", "ing", "sub", "ref_down"])

    def test_preparation_points_up_and_finishing_points_down(self) -> None:
        section = self._section(
            "Hoofddeeg",
            [],
            [Decimal("0")],
            child_refs=[
                ChildReference(
                    label="Voordeeg",
                    weights=[Decimal("200")],
                    total=Decimal("200"),
                    role="voorbereiding",
                ),
                ChildReference(
                    label="Glazuur", weights=[Decimal("50")], total=Decimal("50"), role="afwerking"
                ),
            ],
        )
        family = self._family([section], ["Brood A"])

        rows, row_types = build_family_rows(family, _styles())

        up = rows[row_types.index("ref")][0]
        down = rows[row_types.index("ref_down")][0]
        self.assertTrue(_text(up).startswith("↑"))
        self.assertTrue(_text(down).startswith("↓"))

    def test_every_row_keeps_a_cell_per_product_even_when_empty(self) -> None:
        """Vaste kolommen: een product zonder waarde houdt zijn plek in de rij."""
        section = self._section(
            "Hoofddeeg",
            [
                FamilySectionIngredient(
                    name="Rozijnen",
                    weights_per_product=[Decimal("500"), None, Decimal("300")],
                    total=Decimal("800"),
                )
            ],
            [Decimal("500"), Decimal("0"), Decimal("300")],
        )
        family = self._family([section], ["A", "B", "C"])

        rows, _ = build_family_rows(family, _styles())

        for row in rows:
            self.assertEqual(len(row), 5, f"rij met {[_text(c) for c in row]} mist een kolom")

    def test_ingredient_without_a_weight_renders_an_empty_cell(self) -> None:
        section = self._section(
            "Hoofddeeg",
            [
                FamilySectionIngredient(
                    name="Rozijnen",
                    weights_per_product=[Decimal("500"), None],
                    total=Decimal("500"),
                )
            ],
            [Decimal("500"), Decimal("0")],
        )
        family = self._family([section], ["A", "B"])

        rows, row_types = build_family_rows(family, _styles())

        ingredient_row = rows[row_types.index("ing")]
        self.assertEqual(_text(ingredient_row[3]), "")

    def test_subtotal_totals_only_the_products_that_have_one(self) -> None:
        section = self._section("Hoofddeeg", [], [Decimal("1200"), Decimal("0"), Decimal("800")])
        family = self._family([section], ["A", "B", "C"])

        rows, row_types = build_family_rows(family, _styles())

        subtotal_row = rows[row_types.index("sub")]
        self.assertEqual(_text(subtotal_row[1]), "2,00 kg")
        self.assertEqual(_text(subtotal_row[3]), "")

    def test_prep_notes_are_appended_to_the_section_label(self) -> None:
        section = self._section("Voordeeg", [], [Decimal("0")], prep_notes="16u")
        family = self._family([section], ["A"])

        rows, row_types = build_family_rows(family, _styles())

        self.assertIn("16U", _text(rows[row_types.index("section")][0]).replace("&nbsp;", ""))

    def test_family_without_sections_still_has_its_header(self) -> None:
        family = self._family([], ["A"])

        rows, row_types = build_family_rows(family, _styles())

        self.assertEqual(row_types, ["header", "qty"])
        self.assertEqual(len(rows), 2)


class SpacedTests(SimpleTestCase):
    """Letter-spacing voor de smallcaps-koppen."""

    def test_letters_are_separated_by_a_hard_space_and_uppercased(self) -> None:
        self.assertEqual(spaced("Totaal"), "T&nbsp;O&nbsp;T&nbsp;A&nbsp;A&nbsp;L")

    def test_empty_text_stays_empty(self) -> None:
        self.assertEqual(spaced(""), "")
