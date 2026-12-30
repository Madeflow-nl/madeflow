from __future__ import annotations

from core.test_base import MadeFlowTestCase
from gifts.serializers.signup import (
    GiftConfirmSerializer,
    GiftResendSerializer,
    GiftSignupSerializer,
)


class GiftSignupSerializerTests(MadeFlowTestCase):
    def test_signup_normalizes_email_and_requires_intent(self) -> None:
        serializer = GiftSignupSerializer(
            data={"email": " ANNE@example.com ", "newsletter_requested": True}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["email"], "anne@example.com")
        for data in ({"email": "anne@example.com"}, {"email": "bad", "newsletter_requested": True}):
            self.assertFalse(GiftSignupSerializer(data=data).is_valid())

    def test_confirm_only_takes_a_bounded_token(self) -> None:
        for data in ({}, {"token": ""}, {"token": "x" * 513}):
            self.assertFalse(GiftConfirmSerializer(data=data).is_valid())
        valid = GiftConfirmSerializer(data={"token": "signed", "newsletter_requested": False})
        self.assertTrue(valid.is_valid(), valid.errors)
        self.assertEqual(valid.validated_data, {"token": "signed"})

    def test_resend_requires_uuid_and_explicit_intent(self) -> None:
        data = {
            "email": "anne@example.com",
            "resend_requested": True,
            "request_id": "11111111-1111-4111-8111-111111111111",
        }
        serializer = GiftResendSerializer(data=data)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertFalse(GiftResendSerializer(data={**data, "resend_requested": False}).is_valid())
        self.assertFalse(GiftResendSerializer(data={**data, "request_id": "bad"}).is_valid())
