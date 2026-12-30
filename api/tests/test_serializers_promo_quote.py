"""Buitendeur van de actiecode-quote: alleen code en regels, met grenzen; geen e-mailadres."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.webshop_promo_quote import PromoQuoteLineSerializer, PromoQuoteSerializer


class PromoQuoteSerializerTests(SimpleTestCase):
    def test_limits(self) -> None:
        ok = {"code": "X5", "lines": [{"product_id": 1, "quantity": 1}]}
        serializer = PromoQuoteSerializer(data={**ok, "email": "a@b.nl"})
        self.assertTrue(serializer.is_valid())
        self.assertNotIn("email", serializer.validated_data)
        line = PromoQuoteLineSerializer(data={"product_id": 1, "quantity": 1000})
        self.assertFalse(line.is_valid())
        # Lege mand mag: de deeplink vraagt een quote voor alleen het cadeau.
        self.assertTrue(PromoQuoteSerializer(data={**ok, "lines": []}).is_valid())
        for bad in (
            {**ok, "code": "X" * 41},
            {**ok, "lines": None},
            {**ok, "lines": [{"product_id": 1, "quantity": 0}]},
            {**ok, "lines": [{"product_id": 1, "quantity": 1}] * 101},
        ):
            with self.subTest(bad=bad):
                self.assertFalse(PromoQuoteSerializer(data=bad).is_valid())


class PromoQuotePaymentMethodTests(SimpleTestCase):
    def test_payment_method_is_optional_and_must_be_known(self) -> None:
        ok = {"code": "NODERUNNERS", "lines": []}
        serializer = PromoQuoteSerializer(data=ok)
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["payment_method"], "")
        self.assertTrue(PromoQuoteSerializer(data={**ok, "payment_method": "bitcoin"}).is_valid())
        self.assertFalse(PromoQuoteSerializer(data={**ok, "payment_method": "dogecoin"}).is_valid())


class PromoQuoteLineExtrasTests(SimpleTestCase):
    def test_options_and_text_flag_are_optional_and_bounded(self) -> None:
        line = PromoQuoteLineSerializer(data={"product_id": 1, "quantity": 1})
        self.assertTrue(line.is_valid())
        self.assertEqual(line.validated_data["selected_option_ids"], [])
        self.assertIs(line.validated_data["has_custom_text"], False)
        full = {"product_id": 1, "quantity": 1, "selected_option_ids": [3], "has_custom_text": True}
        self.assertTrue(PromoQuoteLineSerializer(data=full).is_valid())
        for bad in (
            {**full, "selected_option_ids": [0]},
            {**full, "selected_option_ids": [1] * 51},
        ):
            with self.subTest(bad=bad):
                self.assertFalse(PromoQuoteLineSerializer(data=bad).is_valid())
