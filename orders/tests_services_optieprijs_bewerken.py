"""Aantal wijzigen houdt de meerprijs van opties (fix-optieprijs-bij-aantal).

Bewerkschermen sturen de getoonde stukprijs ``unit_price_incl_vat`` mee; bij een B2C-regel is
dat alleen het product. ``update_order_lines`` moet de opties er weer bij tellen, anders rekent
een tafel of afhaalorder na een tik op plus of min te weinig.
"""

from __future__ import annotations

from decimal import Decimal

from orders.models import OrderLine
from orders.services.order_line_pricing import stukprijs_incl_bij_bewerken
from orders.tests_order_edit_options import _OptionTestBase


class AantalWijzigenMetOptieTests(_OptionTestBase):
    """Brood 3,50 + Gesneden 0,50 excl, 9%: stukprijs incl 4,36."""

    def _regel(self, aantal: int = 1) -> OrderLine:
        order = self._order()
        result = self.service.add_order_line(
            order, self.product.id, aantal, selected_option_ids=[self.gesneden.id]
        )
        return OrderLine.objects.get(id=result["line"]["id"])

    def _wijzig(self, line: OrderLine, aantal: int, prijs: Decimal) -> OrderLine:
        self.service.update_order_lines(
            line.order, [{"line_id": line.id, "quantity": aantal, "price": prijs}]
        )
        line.refresh_from_db()
        return line

    def test_bestelmoment_stukprijs_incl(self) -> None:
        line = self._regel()
        self.assertEqual(line.line_total_incl_vat, Decimal("4.36"))

    def test_aantal_omhoog_houdt_de_optie(self) -> None:
        line = self._regel()
        line = self._wijzig(line, 2, line.unit_price_incl_vat)
        self.assertEqual(line.line_total_incl_vat, Decimal("8.72"))
        self.assertEqual(line.unit_price, Decimal("4.00"))

    def test_zelfde_aantal_verandert_niets(self) -> None:
        line = self._regel(3)
        voor = line.line_total_incl_vat
        line = self._wijzig(line, 3, line.unit_price_incl_vat)
        self.assertEqual(line.line_total_incl_vat, voor)

    def test_twee_keer_bewerken_blijft_stabiel(self) -> None:
        line = self._regel()
        line = self._wijzig(line, 2, line.unit_price_incl_vat)
        line = self._wijzig(line, 1, line.unit_price_incl_vat)
        self.assertEqual(line.line_total_incl_vat, Decimal("4.36"))

    def test_nieuwe_productprijs_telt_de_optie_erbij(self) -> None:
        line = self._regel()
        line = self._wijzig(line, 1, Decimal("4.00"))
        self.assertEqual(line.line_total_incl_vat, Decimal("4.55"))  # 4,00 + 0,55
        self.assertEqual(line.unit_price_incl, Decimal("4.00"))

    def test_regel_zonder_optie_ongewijzigd(self) -> None:
        order = self._order()
        result = self.service.add_order_line(order, self.product.id, 1)
        line = OrderLine.objects.get(id=result["line"]["id"])
        line = self._wijzig(line, 2, line.unit_price_incl_vat)
        self.assertEqual(line.line_total_incl_vat, line.unit_price_incl_vat * 2)


class StukprijsHelperTests(_OptionTestBase):
    """De helper zelf: B2B-regels (geen incl-snapshot) krijgen niets extra."""

    def test_b2b_regel_zonder_incl_snapshot(self) -> None:
        order = self._order()
        result = self.service.add_order_line(
            order, self.product.id, 1, selected_option_ids=[self.gesneden.id]
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        line.unit_price_incl = None
        self.assertEqual(stukprijs_incl_bij_bewerken(line, Decimal("4.36")), Decimal("4.36"))
