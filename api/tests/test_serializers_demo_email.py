"""Dedicated tests voor DemoSendEmailSerializer (ADR-0002 buitendeur).

Per CLAUDE.md krijgt elke nieuwe serializer in dezelfde commit een
valid+invalid test.
"""

from __future__ import annotations

from django.test import TestCase

from api.serializers.demo_email import DemoSendEmailSerializer


class DemoSendEmailSerializerTest(TestCase):
    def test_valid_minimal(self) -> None:
        s = DemoSendEmailSerializer(
            data={"email": "jan@example.nl", "template": "order_confirmation"}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["email"], "jan@example.nl")
        self.assertEqual(s.validated_data["template"], "order_confirmation")
        # name/message krijgen lege default.
        self.assertEqual(s.validated_data["name"], "")
        self.assertEqual(s.validated_data["message"], "")

    def test_valid_full(self) -> None:
        s = DemoSendEmailSerializer(
            data={
                "email": "jan@example.nl",
                "template": "support_chat",
                "name": "Bakkerij Jan",
                "message": "Hoe werkt de tour?",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Bakkerij Jan")
        self.assertEqual(s.validated_data["message"], "Hoe werkt de tour?")

    def test_invalid_email_format(self) -> None:
        s = DemoSendEmailSerializer(data={"email": "geen-adres", "template": "x"})
        self.assertFalse(s.is_valid())
        self.assertIn("email", s.errors)

    def test_invalid_missing_email(self) -> None:
        s = DemoSendEmailSerializer(data={"template": "x"})
        self.assertFalse(s.is_valid())
        self.assertIn("email", s.errors)

    def test_invalid_blank_template(self) -> None:
        s = DemoSendEmailSerializer(data={"email": "jan@example.nl", "template": ""})
        self.assertFalse(s.is_valid())
        self.assertIn("template", s.errors)

    def test_message_too_long_rejected(self) -> None:
        s = DemoSendEmailSerializer(
            data={"email": "jan@example.nl", "template": "support_chat", "message": "x" * 2001}
        )
        self.assertFalse(s.is_valid())
        self.assertIn("message", s.errors)
