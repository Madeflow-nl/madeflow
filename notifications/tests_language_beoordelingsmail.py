"""Beoordelingsmail in de mailtaal; de productnaam blijft eigen inhoud (tekstbatch 77T015)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications import services
from notifications.context import build_review_rating_context
from orders.models import Order, OrderLine
from products.models import Product


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@override_settings(MAIL_CONTEXT_EMISSION=True)
class BeoordelingsmailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.email = "anna@example.com"
        self.customer.save()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain <b>aux</b> céréales", vat_category=self.vat_laag
        )

    def verstuur(self, taal: str, met_product: bool = True) -> tuple[str, str]:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="completed",
            order_date=timezone.now(),
            total=Decimal("4.50"),
            language=taal,
        )
        if met_product:
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("4.50"),
                total_price=Decimal("4.50"),
            )
        mail.outbox = []
        self.assertTrue(
            services._send_customer_email(
                order,
                "review_rating",
                "emails/review_request_rating.html",
                build_review_rating_context,
            )
        )
        bericht = mail.outbox[0]
        return str(bericht.subject), platte_tekst(bericht.alternatives[0][0])  # type: ignore[union-attr]

    def test_nl_gelijk_en_productnaam_escaped(self) -> None:
        subject, tekst = self.verstuur("nl")
        self.assertEqual(subject, "Werd je \U0001f929 van je Pain <b>aux</b> céréales?")
        naam = "Pain &lt;b&gt;aux&lt;/b&gt; céréales"
        for zin in (
            f"Hoe vond je je {naam}? Laat het ons weten!",
            "Hoi Anna,",
            f"Werd je \U0001f929 van je {naam}?",
            f"Hoe vond je je {naam}?",
            "Eén klik, klaar!",
        ):
            self.assertIn(zin, tekst)

    def test_duits_engels_frans_en_order_zonder_product(self) -> None:
        subject, tekst = self.verstuur("de")
        self.assertEqual(subject, "Hat dich Pain <b>aux</b> céréales \U0001f929 gemacht?")
        self.assertIn("Ein Klick, fertig!", tekst)
        self.assertIn("Wie fandest du Pain &lt;b&gt;aux&lt;/b&gt; céréales?", tekst)
        self.assertNotIn("Hoe vond", tekst)
        subject, _tekst = self.verstuur("en")
        self.assertEqual(subject, "Were you \U0001f929 about your Pain <b>aux</b> céréales?")
        subject, _tekst = self.verstuur("fr", met_product=False)
        self.assertEqual(subject, "Avez-vous été \U0001f929 par votre commande ?")
        subject, _tekst = self.verstuur("nl", met_product=False)
        self.assertEqual(subject, "Werd je \U0001f929 van je bestelling?")

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("fr"):
            subject, tekst = self.verstuur("fr", met_product=False)
        self.assertEqual(subject, "Werd je \U0001f929 van je bestelling?")
        self.assertIn("Eén klik, klaar!", tekst)
