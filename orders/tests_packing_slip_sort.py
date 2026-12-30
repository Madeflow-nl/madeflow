# mypy: disable-error-code="arg-type,list-item,union-attr"
"""Unit-tests voor orders/services/packing_slip_sort.py.

Service is een pure functie op duck-typed OrderLine-instances. Tests
gebruiken lichte dataclass-stubs ipv DB-objecten - sneller en
benadrukt het contract (alleen `.product` + `.quantity` zijn nodig).
mypy strict-suppress voor dit bestand: stubs zijn geen OrderLine maar
voldoen aan de runtime-interface (duck typing).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.test import TestCase

from orders.services.packing_slip_sort import (
    get_sort_label,
    sort_packing_slip_lines,
)


@dataclass
class _StubProduct:
    sku: str | None = None
    name: str = ""


@dataclass
class _StubLine:
    product: _StubProduct | None
    quantity: int = 0


def _line(sku: str | None = None, name: str = "", qty: int = 0) -> _StubLine:
    return _StubLine(product=_StubProduct(sku=sku, name=name), quantity=qty)


class SortBySkuNaturalTest(TestCase):
    def test_sku_asc_natural(self) -> None:
        lines = [_line(sku=s) for s in ["100", "23", "1", "2", "10"]]
        sorted_lines = sort_packing_slip_lines(lines, "sku", "asc")
        self.assertEqual(
            [str(line.product.sku) for line in sorted_lines],
            ["1", "2", "10", "23", "100"],
        )

    def test_sku_desc_natural(self) -> None:
        lines = [_line(sku=s) for s in ["1", "10", "100", "2", "23"]]
        sorted_lines = sort_packing_slip_lines(lines, "sku", "desc")
        self.assertEqual(
            [str(line.product.sku) for line in sorted_lines],
            ["100", "23", "10", "2", "1"],
        )

    def test_sku_mixed_alphanumeric(self) -> None:
        lines = [_line(sku=s) for s in ["A10", "B1", "A2", "A1"]]
        sorted_lines = sort_packing_slip_lines(lines, "sku", "asc")
        self.assertEqual(
            [str(line.product.sku) for line in sorted_lines],
            ["A1", "A2", "A10", "B1"],
        )

    def test_sku_missing_goes_last_stable(self) -> None:
        a = _line(sku="5", name="A")
        b = _line(sku=None, name="B")
        c = _line(sku="", name="C")
        d = _line(sku="   ", name="D")
        e = _line(sku="1", name="E")
        sorted_lines = sort_packing_slip_lines([a, b, c, d, e], "sku", "asc")
        self.assertEqual(
            [line.product.name for line in sorted_lines],
            ["E", "A", "B", "C", "D"],
        )


class SortByNameTest(TestCase):
    def test_name_asc_casefold(self) -> None:
        lines = [_line(name=n) for n in ["citroen", "Banaan", "appel"]]
        sorted_lines = sort_packing_slip_lines(lines, "name", "asc")
        self.assertEqual(
            [line.product.name for line in sorted_lines],
            ["appel", "Banaan", "citroen"],
        )

    def test_name_desc(self) -> None:
        lines = [_line(name=n) for n in ["appel", "Banaan", "citroen"]]
        sorted_lines = sort_packing_slip_lines(lines, "name", "desc")
        self.assertEqual(
            [line.product.name for line in sorted_lines],
            ["citroen", "Banaan", "appel"],
        )


class SortByQtyTest(TestCase):
    def test_qty_asc(self) -> None:
        lines = [_line(name=n, qty=q) for n, q in [("A", 3), ("B", 12), ("C", 8), ("D", 6)]]
        sorted_lines = sort_packing_slip_lines(lines, "qty", "asc")
        self.assertEqual([line.quantity for line in sorted_lines], [3, 6, 8, 12])

    def test_qty_desc(self) -> None:
        lines = [_line(name=n, qty=q) for n, q in [("A", 3), ("B", 12), ("C", 8), ("D", 6)]]
        sorted_lines = sort_packing_slip_lines(lines, "qty", "desc")
        self.assertEqual([line.quantity for line in sorted_lines], [12, 8, 6, 3])

    def test_qty_zero_not_excluded(self) -> None:
        lines = [_line(name=n, qty=q) for n, q in [("A", 5), ("B", 0), ("C", 3)]]
        sorted_lines = sort_packing_slip_lines(lines, "qty", "asc")
        self.assertEqual([line.quantity for line in sorted_lines], [0, 3, 5])


class SortInputDefenseTest(TestCase):
    def test_empty_input_returns_empty(self) -> None:
        self.assertEqual(sort_packing_slip_lines([], "sku", "asc"), [])

    def test_invalid_strategy_raises(self) -> None:
        with self.assertRaises(ValueError):
            sort_packing_slip_lines([_line(sku="1")], "bogus", "asc")

    def test_invalid_direction_raises(self) -> None:
        with self.assertRaises(ValueError):
            sort_packing_slip_lines([_line(sku="1")], "sku", "sideways")

    def test_input_not_mutated(self) -> None:
        original = [_line(sku=s) for s in ["10", "1"]]
        original_ids = [id(line) for line in original]
        sort_packing_slip_lines(original, "sku", "asc")
        self.assertEqual([id(line) for line in original], original_ids)
        self.assertEqual([str(line.product.sku) for line in original], ["10", "1"])


class GetSortLabelTest(TestCase):
    def test_all_six_combinations(self) -> None:
        expected = {
            ("sku", "asc"): "Gesorteerd op: SKU oplopend",
            ("sku", "desc"): "Gesorteerd op: SKU aflopend",
            ("name", "asc"): "Gesorteerd op: Naam oplopend",
            ("name", "desc"): "Gesorteerd op: Naam aflopend",
            ("qty", "asc"): "Gesorteerd op: Aantal oplopend",
            ("qty", "desc"): "Gesorteerd op: Aantal aflopend",
        }
        for (strategy, direction), label in expected.items():
            with self.subTest(strategy=strategy, direction=direction):
                self.assertEqual(get_sort_label(strategy, direction), label)

    def test_invalid_combination_raises(self) -> None:
        with self.assertRaises(ValueError):
            get_sort_label("bogus", "asc")
        with self.assertRaises(ValueError):
            get_sort_label("sku", "sideways")
