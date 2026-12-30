"""Google-reviewverzoek en de kop van het contactblok in de mailtaal (tekstbatch 77T014)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications import services
from notifications.context import build_payment_failed_context, build_review_google_context
from orders.models import Order


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@override_settings(MAIL_CONTEXT_EMISSION=True)
class ReviewverzoekLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.email = "anna@example.com"
        self.customer.save()
        self.tenant.google_place_id = "PLACE"
        self.tenant.company_phone = "038 123 4567"
        self.tenant.save(update_fields=["google_place_id", "company_phone"])

    def verstuur(self, soort: str, taal: str) -> tuple[str, str]:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="completed",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            language=taal,
        )
        mail.outbox = []
        soorten: dict[str, tuple[str, Callable[..., dict[str, Any]]]] = {
            "google": ("emails/review_request_google.html", build_review_google_context),
            "mislukt": ("emails/payment_failed.html", build_payment_failed_context),
        }
        sjabloon, bouwer = soorten[soort]
        self.assertTrue(services._send_customer_email(order, soort, sjabloon, bouwer))
        bericht = mail.outbox[0]
        return str(bericht.subject), platte_tekst(bericht.alternatives[0][0])  # type: ignore[union-attr]

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.verstuur("google", "nl")
        self.assertEqual(subject, "Was het een cadeautje? \U0001f381")
        for zin in (
            "Hoe was het? We horen het graag!",
            "Hoi Anna,",
            "We hopen dat je hebt genoten van je bestelling!",
            "Je doet ons een groot plezier door anderen te vertellen hoe blij je van ons"
            " wordt! &#128522;",
            "Review achterlaten op Google",
            "Niet helemaal tevreden?",
            "We lossen het graag op!",
        ):
            self.assertIn(zin, tekst)
        _subject, tekst = self.verstuur("mislukt", "nl")
        self.assertIn("Vragen over je bestelling?", tekst)

    def test_duits_engels_frans(self) -> None:
        subject, tekst = self.verstuur("google", "de")
        self.assertEqual(subject, "War es ein Genuss? \U0001f381")
        for zin in ("Nicht ganz zufrieden?", "Wir kümmern uns gern darum!", "Bewertung auf Google"):
            self.assertIn(zin, tekst)
        self.assertNotIn("tevreden", tekst)
        _subject, tekst = self.verstuur("mislukt", "fr")
        self.assertIn("Des questions sur votre commande ?", tekst)
        subject, tekst = self.verstuur("google", "en")
        self.assertEqual(subject, "Was it a treat? \U0001f381")
        self.assertIn("Leave a review on Google", tekst)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.verstuur("google", "de")
        self.assertEqual(subject, "Was het een cadeautje? \U0001f381")
        self.assertIn("Niet helemaal tevreden?", tekst)
        self.assertNotIn("Bewertung", tekst)
