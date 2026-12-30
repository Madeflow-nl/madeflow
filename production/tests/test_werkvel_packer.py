"""Tests voor de werkvel-packer: pure 2D strip packing op getallen.

`SimpleTestCase` (niet `MadeFlowTestCase`): de packer raakt geen database,
geen tenant en geen recept. Alles wat hij weet krijgt hij als getal mee.
"""

from __future__ import annotations

from typing import Any

from django.test import SimpleTestCase

from production.pdfs.werkvel_packer import Item, Page, pack, strip_height, to_flowables


def _item(width: float, height: float, name: str) -> Item:
    return Item(width=width, height=height, payload=name)


def _names(pages: list[Page]) -> list[list[list[list[str]]]]:
    """Vellen naar stroken naar rijen naar payload-namen, zodat asserts leesbaar blijven."""
    return [
        [[[str(item.payload) for item in row.items] for row in strip.rows] for strip in page]
        for page in pages
    ]


def _width_of(table: Any) -> float:
    """Gerenderde breedte via de publieke ReportLab-API."""
    width, _ = table.wrap(10_000, 10_000)
    return float(width)


class PackLayoutTests(SimpleTestCase):
    """Plaatsing van blokken over vellen, stroken en rijen."""

    def test_one_item_one_strip_one_page(self) -> None:
        pages = pack([_item(100, 50, "a")], usable_w=300, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["a"]]]])

    def test_items_stack_in_strip_when_height_allows(self) -> None:
        """Even brede blokken komen onder elkaar in dezelfde strook."""
        items = [_item(100, 40, "a"), _item(100, 40, "b")]

        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["a"], ["b"]]]])

    def test_two_narrow_items_share_a_sub_row_under_a_wide_item(self) -> None:
        """Twee losse recepten passen samen binnen de breedte van de familie erboven."""
        items = [_item(100, 60, "familie"), _item(45, 20, "los-a"), _item(45, 20, "los-b")]

        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["familie"], ["los-a", "los-b"]]]])

    def test_sub_row_keeps_the_height_of_its_tallest_item(self) -> None:
        items = [_item(100, 60, "familie"), _item(45, 20, "laag"), _item(45, 35, "hoog")]

        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        sub_row = pages[0][0].rows[1]
        # Binnen gelijke breedte wint de hoogste; die staat dus vooraan.
        self.assertEqual([str(i.payload) for i in sub_row.items], ["hoog", "laag"])
        self.assertEqual(sub_row.height, 35)
        self.assertEqual(strip_height(pages[0][0], gap=10), 105)

    def test_narrow_item_goes_under_the_wide_one_instead_of_beside_it(self) -> None:
        """Een strook blijft zo breed als zijn eerste blok; naast elkaar is geen optie."""
        items = [_item(100, 60, "breed"), _item(30, 20, "smal")]

        pages = pack(items, usable_w=140, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["breed"], ["smal"]]]])
        self.assertEqual([strip.width for strip in pages[0]], [100])

    def test_second_strip_opens_only_when_the_strip_is_full(self) -> None:
        """Is de strook vol in de hoogte, dan pas gaat het blok ernaast staan."""
        items = [_item(100, 60, "breed"), _item(30, 20, "smal")]

        pages = pack(items, usable_w=140, avail_h=65, gap=10)

        self.assertEqual(_names(pages), [[[["breed"]], [["smal"]]]])
        self.assertEqual([strip.width for strip in pages[0]], [100, 30])

    def test_second_strip_opens_when_width_allows(self) -> None:
        items = [_item(100, 150, "a"), _item(100, 150, "b")]

        pages = pack(items, usable_w=250, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["a"]], [["b"]]]])

    def test_overflow_opens_second_page_when_no_strip_fits(self) -> None:
        items = [_item(100, 150, "a"), _item(100, 150, "b")]

        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["a"]]], [[["b"]]]])

    def test_first_fit_places_later_small_item_back_on_page_one(self) -> None:
        """Na een pagina-wissel hoort een klein blok terug op vel 1 als daar ruimte is."""
        items = [_item(100, 150, "groot"), _item(100, 150, "tweede"), _item(100, 30, "klein")]

        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["groot"], ["klein"]]], [[["tweede"]]]])

    def test_sort_is_width_then_height_descending(self) -> None:
        """Breedste eerst, bij gelijke breedte de hoogste; deterministisch."""
        items = [_item(50, 10, "smal"), _item(80, 10, "breed-laag"), _item(80, 40, "breed-hoog")]

        pages = pack(items, usable_w=80, avail_h=500, gap=10)

        self.assertEqual(_names(pages), [[[["breed-hoog"], ["breed-laag"], ["smal"]]]])

    def test_every_item_comes_back_exactly_once(self) -> None:
        items = [_item(90, 40, f"i{n}") for n in range(12)]

        pages = pack(items, usable_w=200, avail_h=100, gap=5)

        placed = [name for page in _names(pages) for strip in page for row in strip for name in row]
        self.assertEqual(sorted(placed), sorted(f"i{n}" for n in range(12)))


class PackOversizedTests(SimpleTestCase):
    """Blokken die niet op een vel passen: eigen vel of harde fout."""

    def test_item_taller_than_page_gets_own_page(self) -> None:
        items = [_item(100, 40, "normaal"), _item(100, 900, "reus")]

        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["reus"]]], [[["normaal"]]]])
        self.assertTrue(pages[0][0].oversized)
        self.assertFalse(pages[1][0].oversized)

    def test_oversized_page_holds_nothing_else(self) -> None:
        """Een reus krijgt het vel alleen; de rest schuift door."""
        items = [_item(100, 900, "reus"), _item(100, 10, "mini")]

        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        self.assertEqual(_names(pages), [[[["reus"]]], [[["mini"]]]])

    def test_item_wider_than_usable_width_raises(self) -> None:
        with self.assertRaises(ValueError):
            pack([_item(400, 10, "te-breed")], usable_w=300, avail_h=200, gap=10)

    def test_negative_gap_raises(self) -> None:
        with self.assertRaises(ValueError):
            pack([_item(10, 10, "a")], usable_w=300, avail_h=200, gap=-1)

    def test_zero_available_height_raises(self) -> None:
        with self.assertRaises(ValueError):
            pack([_item(10, 10, "a")], usable_w=300, avail_h=0, gap=10)

    def test_empty_input_gives_no_pages(self) -> None:
        self.assertEqual(pack([], usable_w=300, avail_h=200, gap=10), [])


class ToFlowablesTests(SimpleTestCase):
    """Omzetting naar geneste ReportLab-tabellen."""

    def test_one_flowable_per_page(self) -> None:
        items = [_item(100, 150, "a"), _item(100, 150, "b")]
        pages = pack(items, usable_w=100, avail_h=200, gap=10)

        flowables = to_flowables(pages, gap=10)

        self.assertEqual(len(flowables), 2)

    def test_strips_side_by_side_span_their_widths_plus_the_gap(self) -> None:
        items = [_item(100, 50, "a"), _item(80, 50, "b")]
        pages = pack(items, usable_w=250, avail_h=60, gap=10)

        flowables = to_flowables(pages, gap=10)

        self.assertEqual(len(pages[0]), 2)
        self.assertEqual(_width_of(flowables[0]), 190)

    def test_oversized_page_returns_the_payload_unwrapped(self) -> None:
        """Genest in een tabel kan ReportLab niet splitsen; die payload moet los."""
        pages = pack([_item(100, 900, "reus")], usable_w=100, avail_h=200, gap=10)

        flowables = to_flowables(pages, gap=10)

        self.assertEqual(flowables, ["reus"])
