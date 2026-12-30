"""Tests for show_on_order_page field and /api/faq/order-page/ endpoint."""

from __future__ import annotations

import json

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from shop.models import FaqItem


@override_settings(ALLOWED_HOSTS=["*"])
class FaqShowOnOrderPageModelTests(MadeFlowTestCase):
    """Test show_on_order_page field defaults and behaviour."""

    def test_default_is_false(self) -> None:
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Test vraag",
            answer="Test antwoord",
        )
        self.assertFalse(faq.show_on_order_page)

    def test_can_set_true(self) -> None:
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Test vraag",
            answer="Test antwoord",
            show_on_order_page=True,
        )
        faq.refresh_from_db()
        self.assertTrue(faq.show_on_order_page)


@override_settings(ALLOWED_HOSTS=["*"])
class FaqOrderPageApiTests(MadeFlowTestCase):
    """Test the public /api/faq/order-page/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        FaqItem.objects.filter(tenant=self.tenant).delete()

    def test_returns_only_show_on_order_page_items(self) -> None:
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Op bestelpagina",
            answer="Ja",
            show_on_order_page=True,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Niet op bestelpagina",
            answer="Nee",
            show_on_order_page=False,
        )
        resp = self.client.get("/api/faq/order-page/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["question"], "Op bestelpagina")

    def test_filters_inactive_items(self) -> None:
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Actief",
            answer="Ja",
            show_on_order_page=True,
            is_active=True,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Inactief",
            answer="Nee",
            show_on_order_page=True,
            is_active=False,
        )
        resp = self.client.get("/api/faq/order-page/")
        data = resp.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["question"], "Actief")

    def test_sorted_by_sort_order(self) -> None:
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Tweede",
            answer="B",
            sort_order=2,
            show_on_order_page=True,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Eerste",
            answer="A",
            sort_order=1,
            show_on_order_page=True,
        )
        resp = self.client.get("/api/faq/order-page/")
        data = resp.json()
        self.assertEqual(data[0]["question"], "Eerste")
        self.assertEqual(data[1]["question"], "Tweede")

    def test_returns_only_question_and_answer(self) -> None:
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Test",
            answer="Antwoord",
            show_on_order_page=True,
        )
        resp = self.client.get("/api/faq/order-page/")
        data = resp.json()
        # `language` noemt de echte taal van de getoonde tekst (COMMIT_44); verder niets.
        self.assertEqual(set(data[0].keys()), {"question", "answer", "language"})

    def test_empty_when_none_flagged(self) -> None:
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Gewone vraag",
            answer="Antwoord",
            show_on_order_page=False,
        )
        resp = self.client.get("/api/faq/order-page/")
        self.assertEqual(resp.json(), [])

    def test_no_auth_required(self) -> None:
        """Endpoint is public — works without login."""
        self.client.logout()
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Publiek",
            answer="Ja",
            show_on_order_page=True,
        )
        resp = self.client.get("/api/faq/order-page/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()), 1)


@override_settings(ALLOWED_HOSTS=["*"])
class FaqSettingsApiOrderPageTests(MadeFlowTestCase):
    """Test that settings API endpoints handle show_on_order_page."""

    def setUp(self) -> None:
        super().setUp()
        FaqItem.objects.filter(tenant=self.tenant).delete()

    def test_list_includes_show_on_order_page(self) -> None:
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Test",
            answer="A",
            show_on_order_page=True,
        )
        resp = self.client.get("/settings/api/faq/")
        data = resp.json()["items"]
        self.assertIn("show_on_order_page", data[0])
        self.assertTrue(data[0]["show_on_order_page"])

    def test_create_with_show_on_order_page(self) -> None:
        resp = self.client.post(
            "/settings/api/faq/create/",
            data=json.dumps(
                {
                    "question": "Nieuwe vraag",
                    "answer": "Antwoord",
                    "show_on_order_page": True,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(resp.json()["show_on_order_page"])

    def test_update_show_on_order_page(self) -> None:
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Test",
            answer="A",
            show_on_order_page=False,
        )
        resp = self.client.put(
            f"/settings/api/faq/{faq.pk}/",
            data=json.dumps({"show_on_order_page": True}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["show_on_order_page"])
        faq.refresh_from_db()
        self.assertTrue(faq.show_on_order_page)
