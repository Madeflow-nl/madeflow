"""Tests voor de gedeelde mandje-regel-mapper (`orders.services.line_input`).

Deze mapper is de enige bron voor "payload-dict -> OrderLineInput". Loopt hij
uiteen met de buitendeur, dan crasht een kanaal op een regel die de serializer
wel toestaat (de QR-storing van 25 juli 2026).
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from orders.services.line_input import line_input_from_payload


class LineInputFromPayloadTests(MadeFlowTestCase):
    def test_productregel_behoudt_opties_en_tekst(self) -> None:
        """Een productregel mapt product_id, aantal, opties en persoonlijke tekst."""
        result = line_input_from_payload(
            {
                "product_id": 42,
                "quantity": 3,
                "selected_option_ids": [7, 9],
                "custom_text": "Gefeliciteerd",
            }
        )

        self.assertEqual(result.product_id, 42)
        self.assertEqual(result.quantity, 3)
        self.assertEqual(result.selected_option_ids, [7, 9])
        self.assertEqual(result.custom_text, "Gefeliciteerd")
        self.assertIsNone(result.free_amount)
        self.assertFalse(result.is_free_line)

    def test_productregel_zonder_aantal_valt_terug_op_een(self) -> None:
        """Ontbreekt `quantity`, dan is het er één (serializer-default gespiegeld)."""
        result = line_input_from_payload({"product_id": 1})

        self.assertEqual(result.quantity, 1)

    def test_vrije_regel_is_incl_btw_en_draagt_het_plafond(self) -> None:
        """Een vrije regel wordt een vrij-bedrag-input, incl btw, met plafond."""
        result = line_input_from_payload(
            {
                "free_amount": Decimal("12.50"),
                "quantity": 2,
                "vat_category_id": 3,
                "description": "Statiegeld",
            },
            amount_cap=Decimal("250.00"),
        )

        self.assertIsNone(result.product_id)
        self.assertTrue(result.is_free_line)
        self.assertEqual(result.free_amount, Decimal("12.50"))
        self.assertEqual(result.quantity, 2)
        self.assertTrue(result.incl_vat)
        self.assertEqual(result.vat_category_id, 3)
        self.assertEqual(result.description, "Statiegeld")
        self.assertEqual(result.amount_cap, Decimal("250.00"))

    def test_vrije_regel_zonder_plafond_houdt_none(self) -> None:
        """Geeft de caller geen plafond mee, dan blijft amount_cap leeg (free_line beslist)."""
        result = line_input_from_payload(
            {"free_amount": Decimal("5.00"), "preset_id": 2}, amount_cap=None
        )

        self.assertIsNone(result.amount_cap)
        self.assertEqual(result.preset_id, 2)
