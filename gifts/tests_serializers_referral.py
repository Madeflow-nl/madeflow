from __future__ import annotations

from core.test_base import MadeFlowTestCase
from gifts.serializers.referral import GiftReferralPreviewSerializer, GiftReferralSerializer


class GiftReferralSerializerTests(MadeFlowTestCase):
    def test_referral_requires_complete_preview_inputs_and_explicit_send(self) -> None:
        data = {
            "token": "signed",
            "email": " ANNE@example.com ",
            "giver_name": "Sam",
            "first_name": "Anne",
            "send_requested": True,
        }
        serializer = GiftReferralSerializer(data=data)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["email"], "anne@example.com")
        preview = GiftReferralPreviewSerializer(
            data={key: value for key, value in data.items() if key != "send_requested"}
        )
        self.assertTrue(preview.is_valid(), preview.errors)
        for field in data:
            invalid = dict(data)
            del invalid[field]
            with self.subTest(field=field):
                self.assertFalse(GiftReferralSerializer(data=invalid).is_valid())
