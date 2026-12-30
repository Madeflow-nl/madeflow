"""Tests voor FAQ serializers (CLAUDE.md: valid + invalid per serializer)."""

from __future__ import annotations

from django.test import TestCase

from shop.serializers import FaqItemSerializer, FaqReorderSerializer, FaqToggleSerializer


class FaqItemSerializerTests(TestCase):
    def test_valid_minimal(self) -> None:
        s = FaqItemSerializer(data={"question": "Hoe bestel ik?"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["question"], "Hoe bestel ik?")
        # Defaults
        self.assertEqual(s.validated_data.get("answer", ""), "")
        self.assertTrue(s.validated_data.get("is_active", True))
        self.assertFalse(s.validated_data.get("show_on_order_page", False))

    def test_valid_full(self) -> None:
        s = FaqItemSerializer(
            data={
                "question": "Hoe bestel ik?",
                "answer": "<p>Online via de webshop.</p>",
                "is_active": False,
                "show_on_order_page": True,
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["question"], "Hoe bestel ik?")
        self.assertEqual(s.validated_data["answer"], "<p>Online via de webshop.</p>")
        self.assertFalse(s.validated_data["is_active"])
        self.assertTrue(s.validated_data["show_on_order_page"])

    def test_valid_strips_whitespace_in_question(self) -> None:
        s = FaqItemSerializer(data={"question": "   Hoe bestel ik?   "})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["question"], "Hoe bestel ik?")

    def test_invalid_empty_question(self) -> None:
        s = FaqItemSerializer(data={"question": ""})
        self.assertFalse(s.is_valid())
        self.assertIn("question", s.errors)

    def test_invalid_whitespace_only_question(self) -> None:
        s = FaqItemSerializer(data={"question": "   "})
        self.assertFalse(s.is_valid())
        self.assertIn("question", s.errors)

    def test_invalid_missing_question(self) -> None:
        s = FaqItemSerializer(data={"answer": "Geen vraag"})
        self.assertFalse(s.is_valid())
        self.assertIn("question", s.errors)

    def test_invalid_question_too_long(self) -> None:
        s = FaqItemSerializer(data={"question": "x" * 301})
        self.assertFalse(s.is_valid())
        self.assertIn("question", s.errors)


class FaqReorderSerializerTests(TestCase):
    def test_valid_ids(self) -> None:
        s = FaqReorderSerializer(data={"ids": [3, 1, 2]})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["ids"], [3, 1, 2])

    def test_valid_string_digits_coerced(self) -> None:
        s = FaqReorderSerializer(data={"ids": ["3", "1", "2"]})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["ids"], [3, 1, 2])

    def test_invalid_missing_ids(self) -> None:
        s = FaqReorderSerializer(data={})
        self.assertFalse(s.is_valid())
        self.assertIn("ids", s.errors)

    def test_invalid_empty_list(self) -> None:
        s = FaqReorderSerializer(data={"ids": []})
        self.assertFalse(s.is_valid())
        self.assertIn("ids", s.errors)

    def test_invalid_non_integer_id(self) -> None:
        s = FaqReorderSerializer(data={"ids": ["abc"]})
        self.assertFalse(s.is_valid())
        self.assertIn("ids", s.errors)

    def test_invalid_ids_not_a_list(self) -> None:
        s = FaqReorderSerializer(data={"ids": "1,2,3"})
        self.assertFalse(s.is_valid())
        self.assertIn("ids", s.errors)


class FaqToggleSerializerTests(TestCase):
    def test_valid_true(self) -> None:
        s = FaqToggleSerializer(data={"show_faq": True})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIs(s.validated_data["show_faq"], True)

    def test_valid_false(self) -> None:
        s = FaqToggleSerializer(data={"show_faq": False})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIs(s.validated_data["show_faq"], False)

    def test_invalid_missing_show_faq(self) -> None:
        s = FaqToggleSerializer(data={})
        self.assertFalse(s.is_valid())
        self.assertIn("show_faq", s.errors)

    def test_invalid_non_boolean(self) -> None:
        s = FaqToggleSerializer(data={"show_faq": "ja-graag"})
        self.assertFalse(s.is_valid())
        self.assertIn("show_faq", s.errors)
