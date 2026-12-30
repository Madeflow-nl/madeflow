"""De buitendeur voor het opvragen en herdrukken van de laatste pinbon (CCV_9a)."""

from __future__ import annotations

from django.test import SimpleTestCase

from kassa.serializers import PinReceiptSerializer


class PinReceiptSerializerTests(SimpleTestCase):
    def test_zonder_soort_is_het_de_klantbon(self) -> None:
        serializer = PinReceiptSerializer(data={})

        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["kind"], "customer")

    def test_de_drie_soorten_zijn_geldig(self) -> None:
        for soort in ("customer", "merchant", "journal"):
            with self.subTest(soort=soort):
                serializer = PinReceiptSerializer(data={"kind": soort})
                self.assertTrue(serializer.is_valid())
                self.assertEqual(serializer.validated_data["kind"], soort)

    def test_een_andere_soort_wordt_geweigerd(self) -> None:
        for soort in ("alles", "", "e_journal", "customer; drop"):
            with self.subTest(soort=soort):
                self.assertFalse(PinReceiptSerializer(data={"kind": soort}).is_valid())
