"""Kaart "Je vaste bestelling" in de herhaalmails krijgt productfoto's (13 sep 2026).

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from django.test import SimpleTestCase

from notifications.context.recurring_orders import recurring_kaart_context
from recurring_orders.services.mandate_overview import MandateLine


def _product(url: str = "", parent: Any = None) -> Any:
    image = SimpleNamespace(url=url) if url else None
    return SimpleNamespace(image=image, parent=parent)


def _overview(*lines: MandateLine) -> Any:
    return SimpleNamespace(
        lines=list(lines),
        total=Decimal("7.00"),
        ritme_label="Elke zondag",
        period_label="Per week",
    )


class RecurringKaartContextTests(SimpleTestCase):
    def test_foto_als_absolute_url_met_terugval_op_hoofdproduct(self) -> None:
        eigen = MandateLine(1, "Desem", Decimal("3.50"), product=_product("/media/desem.jpg"))
        variant = MandateLine(
            1, "Spelt groot", Decimal("3.50"), product=_product(parent=_product("/media/spelt.jpg"))
        )
        zonder = MandateLine(1, "Verzending", Decimal("0.00"))

        regels = recurring_kaart_context(_overview(eigen, variant, zonder), "shop.test")[
            "kaart_regels"
        ]

        self.assertEqual(
            [r["product_image_url"] for r in regels],
            ["https://shop.test/media/desem.jpg", "https://shop.test/media/spelt.jpg", ""],
        )

    def test_totaal_en_ritme_blijven_zoals_ze_waren(self) -> None:
        context = recurring_kaart_context(
            _overview(MandateLine(2, "Desem", Decimal("7.00"))), "shop.test"
        )

        self.assertEqual(context["kaart_totaal"], "7,00")
        self.assertEqual(context["kaart_ritme_label"], "Elke zondag")
        self.assertTrue(context["prijs_bekend"])
