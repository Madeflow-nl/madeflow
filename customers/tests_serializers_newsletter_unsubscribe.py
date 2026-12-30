from __future__ import annotations

from django.test import SimpleTestCase

from customers.serializers_newsletter import (
    NewsletterOneClickSerializer,
    NewsletterUnsubscribeSerializer,
)


class NewsletterUnsubscribeSerializerTests(SimpleTestCase):
    def test_requires_an_explicit_action(self) -> None:
        for data in ({}, {"requested": True}, {"action": "iets"}):
            self.assertFalse(NewsletterUnsubscribeSerializer(data=data).is_valid())
        for action in ("unsubscribe", "resubscribe"):
            serializer = NewsletterUnsubscribeSerializer(data={"action": action})
            self.assertTrue(serializer.is_valid())
            self.assertEqual(serializer.validated_data, {"action": action})

    def test_one_click_accepts_only_the_rfc8058_body(self) -> None:
        self.assertTrue(
            NewsletterOneClickSerializer(data={"List-Unsubscribe": "One-Click"}).is_valid()
        )
        for data in ({}, {"List-Unsubscribe": "one-click"}, {"action": "unsubscribe"}):
            self.assertFalse(NewsletterOneClickSerializer(data=data).is_valid())
