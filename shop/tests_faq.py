"""
Tests for FAQ model and homepage FAQ section.
"""

from __future__ import annotations

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from shop.models import FaqItem


@override_settings(ALLOWED_HOSTS=["*"])
class FaqModelTest(TestCase):
    """Test the FaqItem model."""

    def setUp(self) -> None:
        """Create tenant for tests."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_faq_item_create_all_fields(self) -> None:
        """FaqItem can be created with all fields."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Hoe bestel ik?",
            answer="<p>Via de <strong>webshop</strong>.</p>",
            sort_order=5,
            is_active=False,
        )
        faq.refresh_from_db()
        self.assertEqual(faq.tenant, self.tenant)
        self.assertEqual(faq.question, "Hoe bestel ik?")
        self.assertIn("<strong>webshop</strong>", faq.answer)
        self.assertEqual(faq.sort_order, 5)
        self.assertFalse(faq.is_active)
        self.assertIsNotNone(faq.created_at)
        self.assertIsNotNone(faq.updated_at)

    def test_faq_item_str(self) -> None:
        """FaqItem string representation should show truncated question."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Dit is een lange vraag die meer dan vijftig karakters bevat en moet worden afgekapt",
            answer="Kort antwoord",
        )
        self.assertEqual(str(faq), "Dit is een lange vraag die meer dan vijftig karakt")

    def test_faq_item_str_short(self) -> None:
        """Short questions are returned as-is."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Korte vraag",
            answer="Antwoord",
        )
        self.assertEqual(str(faq), "Korte vraag")

    def test_faq_item_default_sort_order(self) -> None:
        """FaqItem should have default sort_order of 0."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Test vraag",
            answer="Test antwoord",
        )
        self.assertEqual(faq.sort_order, 0)

    def test_faq_item_default_is_active(self) -> None:
        """FaqItem should be active by default."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Test vraag",
            answer="Test antwoord",
        )
        self.assertTrue(faq.is_active)

    def test_faq_item_ordering(self) -> None:
        """FaqItem queryset should be ordered by sort_order, then created_at."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Derde",
            answer="3",
            sort_order=3,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Eerste",
            answer="1",
            sort_order=1,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Tweede",
            answer="2",
            sort_order=2,
        )
        items = list(FaqItem.objects.all())
        self.assertEqual(items[0].question, "Eerste")
        self.assertEqual(items[1].question, "Tweede")
        self.assertEqual(items[2].question, "Derde")

    def test_tenant_objects_for_tenant(self) -> None:
        """tenant_objects.for_tenant() filters by tenant."""
        other_tenant = Tenant.objects.create(
            domain_verified=True,
            name="Andere Bakkerij",
            slug="andere",
            domain="andere.nl",
        )
        faq_own = FaqItem.objects.create(
            tenant=self.tenant,
            question="Eigen vraag",
            answer="Eigen antwoord",
        )
        FaqItem.objects.create(
            tenant=other_tenant,
            question="Andere vraag",
            answer="Ander antwoord",
        )
        qs = FaqItem.tenant_objects.for_tenant(self.tenant)
        self.assertEqual(list(qs), [faq_own])

    def test_is_active_filtering(self) -> None:
        """Filtering on is_active works correctly."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Actief",
            answer="Ja",
            is_active=True,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Inactief",
            answer="Nee",
            is_active=False,
        )
        active = FaqItem.tenant_objects.for_tenant(self.tenant).filter(is_active=True)
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.first().question, "Actief")

    def test_save_sanitizes_script_tags(self) -> None:
        """Script tags are stripped from answer on save."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="XSS test",
            answer='<p>Hallo</p><script>alert("xss")</script>',
        )
        faq.refresh_from_db()
        self.assertNotIn("<script>", faq.answer)
        self.assertNotIn("</script>", faq.answer)
        self.assertIn("<p>Hallo</p>", faq.answer)

    def test_save_strips_onclick_attribute(self) -> None:
        """Dangerous attributes like onclick are removed."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Onclick test",
            answer='<p onclick="alert(1)">Tekst</p>',
        )
        faq.refresh_from_db()
        self.assertNotIn("onclick", faq.answer)
        self.assertIn("<p>Tekst</p>", faq.answer)

    def test_save_keeps_allowed_tags(self) -> None:
        """Allowed HTML tags survive sanitization."""
        html = (
            "<p>Tekst met <strong>vet</strong> en <em>cursief</em>.</p>"
            "<ul><li>Punt 1</li><li>Punt 2</li></ul>"
            "<ol><li>Stap 1</li></ol>"
            '<a href="https://example.com">link</a>'
            "<h3>Heading</h3>"
            "<blockquote>Quote</blockquote>"
        )
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Allowed tags",
            answer=html,
        )
        faq.refresh_from_db()
        for tag in [
            "<p>",
            "<strong>",
            "<em>",
            "<ul>",
            "<li>",
            "<ol>",
            "<a ",
            "<h3>",
            "<blockquote>",
        ]:
            self.assertIn(tag, faq.answer, f"{tag} should survive sanitization")

    def test_save_with_empty_answer(self) -> None:
        """Empty answer string is accepted."""
        faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Lege vraag",
            answer="",
        )
        faq.refresh_from_db()
        self.assertEqual(faq.answer, "")


@override_settings(ALLOWED_HOSTS=["*"])
class FaqHomepageSectionTest(TestCase):
    """Test the FAQ section on the homepage."""

    def setUp(self) -> None:
        """Create tenant and FAQ items for tests."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            show_faq=True,
        )
        # Delete default FAQ items from data migration
        FaqItem.objects.filter(tenant=self.tenant).delete()

    def test_homepage_shows_faq_section_with_active_items(self) -> None:
        """Homepage renders FAQ section when active items exist."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Hoe bestel ik?",
            answer="<p>Via de webshop.</p>",
            is_active=True,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Veelgestelde vragen")
        self.assertContains(response, "Hoe bestel ik?")
        self.assertContains(response, "Via de webshop.")

    def test_homepage_hides_faq_section_when_no_items(self) -> None:
        """Homepage does not render FAQ section when no items exist."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "home-faq-section")

    def test_homepage_hides_faq_section_when_all_inactive(self) -> None:
        """Homepage does not render FAQ section when all items are inactive."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Inactieve vraag",
            answer="Niet getoond.",
            is_active=False,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "home-faq-section")

    def test_homepage_faq_sort_order(self) -> None:
        """FAQ items are shown in sort_order on the homepage."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Tweede vraag",
            answer="B",
            sort_order=2,
            is_active=True,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Eerste vraag",
            answer="A",
            sort_order=1,
            is_active=True,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        first_pos = content.find("Eerste vraag")
        second_pos = content.find("Tweede vraag")
        self.assertGreater(first_pos, -1)
        self.assertLess(first_pos, second_pos)

    def test_homepage_faq_html_rendered_safe(self) -> None:
        """Answer HTML is rendered via safe filter."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="HTML test",
            answer="<p>Tekst met <strong>vet</strong>.</p>",
            is_active=True,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "<strong>vet</strong>")

    def test_homepage_faq_tenant_isolation(self) -> None:
        """FAQ items from other tenants are not shown."""
        other = Tenant.objects.create(
            domain_verified=True, name="Andere", slug="andere", domain="andere.nl"
        )
        FaqItem.objects.create(
            tenant=other,
            question="Andere bakkerij vraag",
            answer="Niet hier.",
            is_active=True,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "Andere bakkerij vraag")

    def test_faq_url_returns_404(self) -> None:
        """Old /faq/ URL should return 404."""
        response = self.client.get("/faq/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 404)

    def test_footer_no_faq_link(self) -> None:
        """Footer should not contain a link to /faq/."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Test",
            answer="Test",
            is_active=True,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "/faq/")

    def test_homepage_shows_faq_when_toggle_on_and_items_exist(self) -> None:
        """FAQ section visible when show_faq=True and active items exist."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Toggle aan vraag",
            answer="<p>Zichtbaar</p>",
            is_active=True,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Veelgestelde vragen")
        self.assertContains(response, "Toggle aan vraag")

    def test_homepage_hides_faq_when_toggle_off(self) -> None:
        """FAQ section hidden when show_faq=False, even with active items."""
        self.tenant.show_faq = False
        Tenant.objects.filter(pk=self.tenant.pk).update(show_faq=False)
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Onzichtbare vraag",
            answer="<p>Niet getoond</p>",
            is_active=True,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "home-faq-section")
        self.assertNotContains(response, "Onzichtbare vraag")

    def test_homepage_hides_faq_when_toggle_on_but_no_active_items(self) -> None:
        """FAQ section hidden when show_faq=True but no active items exist."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Inactief",
            answer="Niet zichtbaar",
            is_active=False,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "home-faq-section")
