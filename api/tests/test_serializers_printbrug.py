"""Tests voor de invoer van de printbrug (PLAN_BONPRINTERS C5b, ADR-0024)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.printbrug import PrintResultaatSerializer


class PrintResultaatSerializerTests(SimpleTestCase):
    def test_standaardwaarden(self) -> None:
        s = PrintResultaatSerializer(data={"geprint": True})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data, {"geprint": True, "printerstatus": "ok", "melding": ""})

    def test_onbekende_status_en_te_lange_melding_vallen_af(self) -> None:
        self.assertFalse(
            PrintResultaatSerializer(
                data={"geprint": False, "printerstatus": "onbekend"}
            ).is_valid()
        )
        self.assertFalse(
            PrintResultaatSerializer(data={"geprint": False, "melding": "x" * 201}).is_valid()
        )
        self.assertFalse(PrintResultaatSerializer(data={}).is_valid())
