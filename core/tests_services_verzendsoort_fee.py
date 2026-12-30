"""Verzendprijs per verzendsoort: shipping_fee_for_display en update_shipping_fee (COMMIT_11)."""

from __future__ import annotations

from decimal import Decimal

from core.services.bestelproces import shipping_fee_for_display, update_shipping_fee
from orders.tests_services_verzendproduct_keuze import VerzendproductOpzet


class VerzendsoortFeeTests(VerzendproductOpzet):
    def test_shipping_fee_for_display_default_bezorgen(self) -> None:
        fee = shipping_fee_for_display(self.tenant, self.price_category, None)
        assert fee is not None
        self.assertEqual(fee.price, Decimal("2.50"))

    def test_shipping_fee_for_display_per_soort(self) -> None:
        fee = shipping_fee_for_display(self.tenant, self.price_category, None, "brievenbuspakje")
        assert fee is not None
        self.assertEqual(fee.price, Decimal("3.95"))
        with self.assertRaises(ValueError):
            shipping_fee_for_display(self.tenant, self.price_category, None, "onzin")

    def test_update_shipping_fee_raakt_alleen_gekozen_soort(self) -> None:
        update_shipping_fee(self.tenant, Decimal("3.50"), "brievenbuspakje")
        brief = shipping_fee_for_display(self.tenant, self.price_category, None, "brievenbuspakje")
        bezorg = shipping_fee_for_display(self.tenant, self.price_category, None)
        assert brief is not None and bezorg is not None
        self.assertEqual(brief.price, Decimal("3.50"))
        self.assertEqual(bezorg.price, Decimal("2.50"))
