"""FAQ, juridische teksten en openingstijden in de taal van de bezoeker (COMMIT_44)."""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from orders.models import PickupLocation, PickupLocationTranslation
from shop.defaults import DEFAULT_PRIVACY
from shop.models import FaqItem, FaqItemTranslation, TenantTextTranslation
from shop.services.translated_content import faq_teksten, openingstijden, winkelteksten

RELATIE = {"faq": "faq_item", "tenant": "tenant", "pickup_location": "location"}
MODEL = {
    "faq": FaqItemTranslation,
    "tenant": TenantTextTranslation,
    "pickup_location": PickupLocationTranslation,
}


@override_settings(ALLOWED_HOSTS=["*"])
class TranslatedShopContentTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.legal_terms_title = "Voorwaarden"
        self.tenant.legal_terms_content = "Bestellen kan tot 2 dagen vooraf."
        self.tenant.save()
        cache.clear()
        self.faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Kan ik afhalen?",
            answer="<p>Ja, op zaterdag.</p>",
            show_on_order_page=True,
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, opening_hours="Wo+Vr 8-17"
        )
        self.translate(self.faq, "faq", "question", "Can I pick up?")
        self.translate(self.faq, "faq", "answer", "<p>Yes, on Saturday.</p>")
        self.translate(self.tenant, "tenant", "legal_terms_title", "Terms")
        self.translate(self.tenant, "tenant", "legal_terms_content", "Order up to 2 days ahead.")
        self.translate(self.location, "pickup_location", "opening_hours", "Wed+Fri 8-17")

    def translate(self, source: Any, kind: str, veld: str, text: str, tenant: Any = None) -> None:
        values = {
            "tenant": tenant or self.tenant,
            "field": veld,
            "language": "en",
            "text": text,
            "translation_version": 1,
            "source_hash": object_source_hash(source, kind, veld),
        }
        values[RELATIE[kind]] = source  # bij "tenant" is de bron de tenant zelf
        MODEL[kind].objects.create(**values)  # type: ignore[attr-defined]

    def get(self, path: str, language: str) -> Any:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return response

    def html(self, path: str, language: str) -> str:
        html = " ".join(self.get(path, language).content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_order_page_faq_is_translated_and_names_its_language(self) -> None:
        rows = self.get("/api/faq/order-page/", "en").json()
        self.assertEqual(
            rows,
            [
                {
                    "question": "Can I pick up?",
                    "answer": "<p>Yes, on Saturday.</p>",
                    "language": "en",
                }
            ],
        )
        FaqItem.objects.filter(pk=self.faq.pk).update(question="Kan ik ophalen?")
        stale = self.get("/api/faq/order-page/", "en").json()[0]
        self.assertEqual((stale["question"], stale["language"]), ("Kan ik ophalen?", "nl"))
        self.assertEqual(stale["answer"], "<p>Yes, on Saturday.</p>")
        dutch = self.get("/api/faq/order-page/", "nl").json()[0]
        self.assertEqual((dutch["question"], dutch["language"]), ("Kan ik ophalen?", "nl"))

    def test_terms_page_shows_translation_and_marks_dutch_fallback(self) -> None:
        html = self.html("/voorwaarden/", "en")
        self.assertIn('<h1 class="legal-title">Terms</h1>', html)
        self.assertIn("Order up to 2 days ahead.", html)
        self.assertNotIn("Bestellen kan", html)
        self.tenant.legal_terms_content = "Bestellen kan tot 3 dagen vooraf."
        self.tenant.save()
        html = self.html("/voorwaarden/", "en")
        self.assertIn('<div class="legal-content" lang="nl"><p>Bestellen kan tot 3', html)
        self.assertIn('<h1 class="legal-title">Terms</h1>', html)
        dutch = self.html("/voorwaarden/", "nl")
        self.assertIn('<h1 class="legal-title">Voorwaarden</h1>', dutch)
        self.assertNotIn('lang="nl"><p>Bestellen', dutch)

    def test_default_legal_text_stays_and_is_marked_dutch(self) -> None:
        html = self.html("/privacy/", "en")
        # De standaardtitel is vertaald (44T006); de standaardtekst blijft NL en gemarkeerd.
        self.assertIn('<h1 class="legal-title">Privacy statement</h1>', html)
        self.assertIn('<div class="legal-content" lang="nl">', html)
        self.assertIn(DEFAULT_PRIVACY.split("\n")[0].strip()[:30], html)

    def test_free_text_opening_hours_translated_schedule_untouched(self) -> None:
        rooster = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            is_active=True,
            opening_hours="Za 8-13",
            opening_schedule={"6": {"open": True, "from": "08:00", "until": "13:00"}},
        )
        self.translate(rooster, "pickup_location", "opening_hours", "Sat 8-13")
        rows = {row["id"]: row for row in self.get("/api/pickup-locations/", "en").json()}
        self.assertEqual(rows[self.location.pk]["opening_hours"], "Wed+Fri 8-17")
        # Het rooster wint van de vrije tekst; alleen de dagafkorting volgt de taal (73T006).
        self.assertEqual(rows[rooster.pk]["opening_hours"], "Sa 08:00-13:00")
        PickupLocation.objects.filter(pk=self.location.pk).update(opening_hours="Wo 8-17")
        rows = {row["id"]: row for row in self.get("/api/pickup-locations/", "en").json()}
        self.assertEqual(rows[self.location.pk]["opening_hours"], "Wo 8-17")

    def test_other_tenant_translation_never_shown_and_dutch_costs_no_query(self) -> None:
        other = FaqItem.objects.create(
            tenant=self.other_tenant, question="Vraag", answer="Antwoord", show_on_order_page=True
        )
        self.translate(other, "faq", "question", "Question", tenant=self.other_tenant)
        questions = [row["question"] for row in self.get("/api/faq/order-page/", "en").json()]
        self.assertEqual(questions, ["Can I pick up?"])
        with self.assertNumQueries(0):
            texts = winkelteksten(tenant=self.tenant, language="nl")
        self.assertEqual(texts["legal_terms_title"].text, "Voorwaarden")
        with CaptureQueriesContext(connection) as ctx:
            winkelteksten(tenant=self.tenant, language="en")
        self.assertEqual(len(ctx.captured_queries), 1)

    def test_services_resolve_per_field_in_one_query_per_kind(self) -> None:
        with self.assertNumQueries(1):
            faq = faq_teksten(tenant=self.tenant, language="en", items=[self.faq])
        self.assertEqual(faq[(self.faq.pk, "answer")].text, "<p>Yes, on Saturday.</p>")
        with self.assertNumQueries(1):
            hours = openingstijden(tenant=self.tenant, language="en", locations=[self.location])
        self.assertEqual(hours[(self.location.pk, "opening_hours")].language, "en")
        with self.assertNumQueries(0):
            faq_teksten(tenant=self.tenant, language="en", items=[])
