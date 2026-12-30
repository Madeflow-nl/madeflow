"""GiftQuoteSerializer: precies één credential, alleen afhalen, gewone mandregels."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from gifts.serializers.quote import GiftQuoteSerializer


class GiftQuoteSerializerTests(MadeFlowTestCase):
    def test_code_only_pickup_is_valid_with_empty_cart(self) -> None:
        serializer = GiftQuoteSerializer(data={"gift_code": " ABCD "})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["lines"], [])
        self.assertEqual(serializer.validated_data["fulfilment_type"], "pickup")

    def test_missing_or_double_credential_is_refused(self) -> None:
        serializer = GiftQuoteSerializer(data={})
        self.assertFalse(serializer.is_valid())
        self.assertIn("gift_code", serializer.errors)

    def test_delivery_is_refused_at_the_door(self) -> None:
        serializer = GiftQuoteSerializer(data={"gift_code": "x", "fulfilment_type": "delivery"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("fulfilment_type", serializer.errors)
        serializer = GiftQuoteSerializer(data={"gift_code": "x", "gift_token": "y"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("gift_code", serializer.errors)
