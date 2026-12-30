"""Vorm van de getoonde optieversie in een webshopregel (COMMIT_49C001)."""

from __future__ import annotations

from typing import Any

from api.serializers.webshop_order import OrderLineInputSerializer, ShownOptionSerializer
from core.test_base import MadeFlowTestCase


class ShownOptionSerializerTests(MadeFlowTestCase):
    def test_only_language_and_version_never_text(self) -> None:
        ok = ShownOptionSerializer(data={"option_id": 3, "language": "fr", "version": 2})
        self.assertTrue(ok.is_valid(), ok.errors)
        self.assertEqual(set(ok.validated_data), {"option_id", "language", "version"})
        for bad in (
            {"option_id": 3, "language": "es", "version": 2},
            {"option_id": 3, "language": "fr", "version": 0},
            {"option_id": 0, "language": "nl", "version": None},
        ):
            with self.subTest(bad=bad):
                self.assertFalse(ShownOptionSerializer(data=bad).is_valid())

    def test_line_requires_exactly_the_selected_options(self) -> None:
        def line(shown: list[dict[str, Any]]) -> OrderLineInputSerializer:
            return OrderLineInputSerializer(
                data={
                    "product_id": 1,
                    "quantity": 1,
                    "selected_option_ids": [3, 4],
                    "shown_options": shown,
                }
            )

        both = [{"option_id": i, "language": "nl", "version": None} for i in (3, 4)]
        self.assertTrue(line(both).is_valid())
        self.assertFalse(line(both[:1]).is_valid())
        self.assertFalse(line(both + both[:1]).is_valid())
