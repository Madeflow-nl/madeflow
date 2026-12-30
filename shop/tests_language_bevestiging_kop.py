"""Bovenkant van de bevestigingspagina in vier talen (tekstbatch 81T001).

Productnamen en het e-mailadres blijven letterlijk; het adres wordt ge-escaped.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine
from products.models import Product

REGELS = {
    "nl": (
        "<title> Bestelling bevestigd - Default </title>",
        "Bedankt, Anna!",
        "is ontvangen en wordt met zorg voor je klaargemaakt.",
        "Een bevestiging is verstuurd naar <strong>anna@example.com</strong>",
        "Niet ontvangen? Check je spam-map.",
        "Wat heb je besteld",
        "Je gegevens",
    ),
    "en": (
        "<title> Order confirmed - Default </title>",
        "Thank you, Anna!",
        "has been received and is being prepared with care for you.",
        "A confirmation has been sent to <strong>anna@example.com</strong>",
        "What you ordered",
        "Your details",
    ),
    "de": ("Danke, Anna!", "Eine Bestätigung wurde an <strong>anna@example.com</strong> gesendet"),
    "fr": ("Merci, Anna !", "Pas reçu ? Vérifiez vos courriers indésirables.", "Vos coordonnées"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BevestigingKopLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        self.product = Product.objects.create(name="Pain aux céréales", tenant=self.tenant)

    def order(self, email: str = "anna@example.com") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=3),
            order_date=timezone.now(),
            total=Decimal("4.50"),
            billing_name="Anna de Vries",
            billing_email=email,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("4.50"),
            total_price=Decimal("4.50"),
            total_tax=Decimal("0.37"),
            tax_rate=Decimal("0.09"),
        )
        return order

    def html(self, order: Order, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(f"/bevestiging/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return re.sub(r"[ \t\r\n]+", " ", response.content.decode())

    def test_bovenkant_volgt_de_taal(self) -> None:
        order = self.order()
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(order, language)
                for regel in regels:
                    self.assertIn(regel, html)
                self.assertIn("Pain aux céréales", html)

    def test_email_wordt_geescaped(self) -> None:
        html = self.html(self.order(email="a<b>@example.com"), "en")
        self.assertIn("<strong>a&lt;b&gt;@example.com</strong>", html)
