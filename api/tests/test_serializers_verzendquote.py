"""VerzendquoteSerializer: alleen product-id, aantal en fulfilment-type (COMMIT_13b)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.webshop_verzendquote import (
    VerzendquoteRegelSerializer,
    VerzendquoteSerializer,
)


class VerzendquoteSerializerTests(SimpleTestCase):
    def test_geldig_en_extra_velden_genegeerd(self) -> None:
        serializer = VerzendquoteSerializer(
            data={
                "lines": [{"product_id": 3, "quantity": 2, "prijs": "0"}],
                "fulfilment_type": "delivery",
                "soort": "brievenbuspakje",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(
            serializer.validated_data,
            {"lines": [{"product_id": 3, "quantity": 2}], "fulfilment_type": "delivery"},
        )

    def test_grenzen(self) -> None:
        for data in (
            {"lines": [], "fulfilment_type": "delivery"},
            {"lines": [{"product_id": 1, "quantity": 1}] * 101, "fulfilment_type": "delivery"},
            {"lines": [{"product_id": 1, "quantity": 1}], "fulfilment_type": "counter"},
        ):
            with self.subTest(data=str(data)[:40]):
                self.assertFalse(VerzendquoteSerializer(data=data).is_valid())

    def test_regel_aantal(self) -> None:
        for aantal, geldig in ((1, True), (999, True), (0, False), (1000, False), (-1, False)):
            with self.subTest(aantal=aantal):
                serializer = VerzendquoteRegelSerializer(data={"product_id": 1, "quantity": aantal})
                self.assertEqual(serializer.is_valid(), geldig)

    def test_gratis_lines_optioneel_en_hooguit_een(self) -> None:
        basis = {"lines": [{"product_id": 1, "quantity": 1}], "fulfilment_type": "delivery"}
        met = VerzendquoteSerializer(
            data={**basis, "gratis_lines": [{"product_id": 2, "quantity": 1}]}
        )
        self.assertTrue(met.is_valid(), met.errors)
        self.assertEqual(met.validated_data["gratis_lines"], [{"product_id": 2, "quantity": 1}])
        twee = {**basis, "gratis_lines": [{"product_id": 2, "quantity": 1}] * 2}
        self.assertFalse(VerzendquoteSerializer(data=twee).is_valid())
