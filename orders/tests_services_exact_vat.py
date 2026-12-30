"""Tests: een met de hand aangepast btw-bedrag in Exact is een verschil (keuze eigenaar 26 nov, 2a)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from orders.services.providers import exact_month_check as month_check
from orders.services.providers.exact_vat import vat_matches
from orders.tests_services_exact_month_check import MAAND, MonthCheckTests
from orders.tests_services_exact_readback import ReadbackBase

_NEGEN = {"0.0900": "3"}


class VatMatchesTests(MadeFlowTestCase):
    def test_btw_uit_het_bedrag_inclusief_met_een_cent_speling_per_regel(self) -> None:
        amounts = {"omzet|3": Decimal("109.00"), "kas|": Decimal("-109.00")}
        self.assertTrue(vat_matches({"3": Decimal("9.00")}, amounts, _NEGEN))
        self.assertTrue(vat_matches({"3": Decimal("-9.01")}, amounts, _NEGEN))
        self.assertFalse(vat_matches({"3": Decimal("9.02")}, amounts, _NEGEN))
        self.assertFalse(vat_matches({}, amounts, _NEGEN))

    def test_code_zonder_eenduidig_tarief_telt_niet(self) -> None:
        amounts = {"omzet|7": Decimal("109.00")}
        self.assertTrue(vat_matches({"7": Decimal("50.00")}, amounts, _NEGEN))
        both = {"0.0900": "7", "0.2100": "7"}
        self.assertTrue(vat_matches({"7": Decimal("50.00")}, amounts, both))


class ReadbackVatTests(ReadbackBase):
    def _shift_vat(self, amount: float) -> None:
        self._run()
        self.assertTrue(self._last().matches)
        original = self.exact._lines

        def shifted(book: dict[str, Any]) -> list[dict[str, Any]]:
            rows = original(book)
            for row in rows:
                if row.get("VATCode"):
                    # Kasboekregel: exclusief plus btw; met de hand aangepaste btw laat het
                    # bedrag inclusief staan.
                    row["AmountVATFC"] += amount
                    row["AmountFC"] -= amount
            return rows

        patcher = patch.object(self.exact, "_lines", side_effect=shifted)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.exact.touch(self.entry_id)
        self._run()

    def test_btw_met_de_hand_aangepast_is_gewijzigd(self) -> None:
        self._shift_vat(2.0)
        self.assertFalse(self._last().matches)

    def test_een_cent_afronden_is_niet_gewijzigd(self) -> None:
        self._shift_vat(0.01)
        self.assertTrue(self._last().matches)


class MonthVatTests(MonthCheckTests):
    def test_btw_meer_dan_een_euro_is_een_verschil(self) -> None:
        self.exact.vat_shift = 1.5
        check = month_check.check_month(self.config, MAAND)
        self.assertEqual(check.status, month_check.DIFFERENT)
        self.assertEqual(check.deviation, Decimal("1.50"))
        self.assertTrue(any("meer dan afronden" in line for line in check.lines))

    def test_een_euro_is_nog_afronden(self) -> None:
        self.exact.vat_shift = 1.0
        self.assertEqual(month_check.check_month(self.config, MAAND).status, month_check.OK)
