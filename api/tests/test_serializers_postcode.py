"""Buitendeur van GET /api/postcode/ (docs/features/checkout-post.md, punt 6)."""

from __future__ import annotations

from api.serializers.webshop_postcode import PostcodeQuerySerializer
from core.test_base import MadeFlowTestCase


class PostcodeQuerySerializerTests(MadeFlowTestCase):
    def test_geldig_en_genormaliseerd(self) -> None:
        serializer = PostcodeQuerySerializer(data={"postcode": "6721 sv", "huisnummer": "6"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data, {"postcode": "6721SV", "huisnummer": 6})

    def test_onzin_geweigerd(self) -> None:
        for data in (
            {"postcode": "https://evil.test", "huisnummer": "1"},
            {"postcode": "1234AB", "huisnummer": "12a"},
            {"postcode": "1234AB", "huisnummer": "0"},
            {"postcode": "1234AB"},
        ):
            with self.subTest(data=data):
                self.assertFalse(PostcodeQuerySerializer(data=data).is_valid())
