"""Tests for FAQ settings API endpoints."""

from __future__ import annotations

import json

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from shop.models import FaqItem


class FaqSettingsBase(MadeFlowTestCase):
    """Base class that clears default FAQ items from data migration."""

    def setUp(self) -> None:
        super().setUp()
        FaqItem.objects.filter(tenant=self.tenant).delete()


@override_settings(ALLOWED_HOSTS=["*"])
class FaqApiListTest(FaqSettingsBase):
    """Test GET /settings/api/faq/."""

    def test_list_empty(self) -> None:
        """Empty tenant returns empty list."""
        resp = self.client.get("/settings/api/faq/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["items"], [])

    def test_list_with_items(self) -> None:
        """Items are returned ordered by sort_order."""
        FaqItem.objects.create(tenant=self.tenant, question="Tweede", answer="B", sort_order=2)
        FaqItem.objects.create(tenant=self.tenant, question="Eerste", answer="A", sort_order=1)
        resp = self.client.get("/settings/api/faq/")
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["question"], "Eerste")
        self.assertEqual(items[1]["question"], "Tweede")

    def test_list_tenant_isolation(self) -> None:
        """Items from other tenants are not returned."""
        from core.models import Tenant

        other = Tenant.objects.create(name="Andere", slug="andere")
        FaqItem.objects.create(tenant=self.tenant, question="Eigen", answer="A")
        FaqItem.objects.create(tenant=other, question="Ander", answer="B")
        resp = self.client.get("/settings/api/faq/")
        items = resp.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["question"], "Eigen")


@override_settings(ALLOWED_HOSTS=["*"])
class FaqApiCreateTest(FaqSettingsBase):
    """Test POST /settings/api/faq/create/."""

    def test_create_valid(self) -> None:
        """Valid payload creates item and returns 201."""
        resp = self.client.post(
            "/settings/api/faq/create/",
            json.dumps({"question": "Hoe bestel ik?", "answer": "<p>Via de webshop.</p>"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data["question"], "Hoe bestel ik?")
        self.assertTrue(FaqItem.objects.filter(pk=data["id"]).exists())

    def test_create_empty_question(self) -> None:
        """Empty question returns 400."""
        resp = self.client.post(
            "/settings/api/faq/create/",
            json.dumps({"question": "", "answer": "Antwoord"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_create_sanitizes_html(self) -> None:
        """Script tags in answer are stripped on create."""
        resp = self.client.post(
            "/settings/api/faq/create/",
            json.dumps(
                {
                    "question": "XSS?",
                    "answer": '<p>OK</p><script>alert("x")</script>',
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        item = FaqItem.objects.get(pk=resp.json()["id"])
        self.assertNotIn("<script>", item.answer)
        self.assertIn("<p>OK</p>", item.answer)

    def test_create_auto_sort_order(self) -> None:
        """New items get sort_order after existing items."""
        FaqItem.objects.create(tenant=self.tenant, question="A", answer="A", sort_order=5)
        resp = self.client.post(
            "/settings/api/faq/create/",
            json.dumps({"question": "B", "answer": "B"}),
            content_type="application/json",
        )
        self.assertEqual(resp.json()["sort_order"], 6)


@override_settings(ALLOWED_HOSTS=["*"])
class FaqApiUpdateTest(FaqSettingsBase):
    """Test PUT /settings/api/faq/<id>/."""

    def setUp(self) -> None:
        super().setUp()
        self.item = FaqItem.objects.create(tenant=self.tenant, question="Oud", answer="<p>Oud</p>")

    def test_update_valid(self) -> None:
        """Valid PUT updates the item."""
        resp = self.client.put(
            f"/settings/api/faq/{self.item.pk}/",
            json.dumps({"question": "Nieuw", "answer": "<p>Nieuw</p>"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.question, "Nieuw")

    def test_update_partial(self) -> None:
        """Partial update only changes supplied fields."""
        resp = self.client.put(
            f"/settings/api/faq/{self.item.pk}/",
            json.dumps({"is_active": False}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_active)
        self.assertEqual(self.item.question, "Oud")

    def test_update_other_tenant_404(self) -> None:
        """Cannot update item from another tenant."""
        from core.models import Tenant

        other = Tenant.objects.create(name="Andere", slug="andere")
        other_item = FaqItem.objects.create(tenant=other, question="X", answer="Y")
        resp = self.client.put(
            f"/settings/api/faq/{other_item.pk}/",
            json.dumps({"question": "Hacked"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 404)


@override_settings(ALLOWED_HOSTS=["*"])
class FaqApiDeleteTest(FaqSettingsBase):
    """Test DELETE /settings/api/faq/<id>/delete/."""

    def test_delete_valid(self) -> None:
        """Valid DELETE removes the item."""
        item = FaqItem.objects.create(tenant=self.tenant, question="Weg", answer="Weg")
        resp = self.client.delete(f"/settings/api/faq/{item.pk}/delete/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(FaqItem.objects.filter(pk=item.pk).exists())

    def test_delete_other_tenant_404(self) -> None:
        """Cannot delete item from another tenant."""
        from core.models import Tenant

        other = Tenant.objects.create(name="Andere", slug="andere")
        other_item = FaqItem.objects.create(tenant=other, question="X", answer="Y")
        resp = self.client.delete(f"/settings/api/faq/{other_item.pk}/delete/")
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(FaqItem.objects.filter(pk=other_item.pk).exists())


@override_settings(ALLOWED_HOSTS=["*"])
class FaqApiReorderTest(FaqSettingsBase):
    """Test POST /settings/api/faq/reorder/."""

    def test_reorder(self) -> None:
        """Reorder updates sort_order based on position in ids list."""
        a = FaqItem.objects.create(tenant=self.tenant, question="A", answer="A", sort_order=0)
        b = FaqItem.objects.create(tenant=self.tenant, question="B", answer="B", sort_order=1)
        c = FaqItem.objects.create(tenant=self.tenant, question="C", answer="C", sort_order=2)
        # Reverse order
        resp = self.client.post(
            "/settings/api/faq/reorder/",
            json.dumps({"ids": [c.pk, b.pk, a.pk]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        a.refresh_from_db()
        b.refresh_from_db()
        c.refresh_from_db()
        self.assertEqual(c.sort_order, 0)
        self.assertEqual(b.sort_order, 1)
        self.assertEqual(a.sort_order, 2)

    def test_reorder_rejects_non_integer_ids(self) -> None:
        """Niet-integer ids worden door de serializer afgewezen met een 400."""
        resp = self.client.post(
            "/settings/api/faq/reorder/",
            json.dumps({"ids": ["abc", "def"]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_reorder_noop_when_already_correct(self) -> None:
        """Items die al de juiste sort_order hebben, krijgen geen UPDATE."""
        a = FaqItem.objects.create(tenant=self.tenant, question="A", answer="A", sort_order=0)
        b = FaqItem.objects.create(tenant=self.tenant, question="B", answer="B", sort_order=1)
        # Dezelfde volgorde - geen wijziging nodig
        resp = self.client.post(
            "/settings/api/faq/reorder/",
            json.dumps({"ids": [a.pk, b.pk]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.sort_order, 0)
        self.assertEqual(b.sort_order, 1)


@override_settings(ALLOWED_HOSTS=["*"])
class FaqApiAuthTest(FaqSettingsBase):
    """Test that FAQ API requires staff login."""

    def test_anonymous_redirects(self) -> None:
        """Anonymous user is redirected to login."""
        self.client.logout()
        resp = self.client.get("/settings/api/faq/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)  # type: ignore[attr-defined]

    def test_faq_tab_visible(self) -> None:
        """FAQ tab is accessible in settings."""
        resp = self.client.get("/settings/faq/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "faqManager")


@override_settings(ALLOWED_HOSTS=["*"])
class FaqToggleApiTest(FaqSettingsBase):
    """Test GET/POST /settings/api/faq/toggle/."""

    def test_get_returns_current_value(self) -> None:
        """GET returns the current show_faq value."""
        resp = self.client.get("/settings/api/faq/toggle/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["show_faq"])

    def test_post_enables_toggle(self) -> None:
        """POST with show_faq=true enables the toggle."""
        resp = self.client.post(
            "/settings/api/faq/toggle/",
            json.dumps({"show_faq": True}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["show_faq"])
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.show_faq)

    def test_post_disables_toggle(self) -> None:
        """POST with show_faq=false disables the toggle."""
        from core.models import Tenant

        Tenant.objects.filter(pk=self.tenant.pk).update(show_faq=True)
        self.tenant.refresh_from_db()
        resp = self.client.post(
            "/settings/api/faq/toggle/",
            json.dumps({"show_faq": False}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["show_faq"])
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.show_faq)

    def test_toggle_persists_after_reload(self) -> None:
        """Toggle value persists (verified via subsequent GET)."""
        self.client.post(
            "/settings/api/faq/toggle/",
            json.dumps({"show_faq": True}),
            content_type="application/json",
        )
        resp = self.client.get("/settings/api/faq/toggle/")
        self.assertTrue(resp.json()["show_faq"])
