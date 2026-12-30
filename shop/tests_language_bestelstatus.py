"""Bestelstatuspagina in vier talen (tekstbatches 81T005 en 81T006)."""

from __future__ import annotations

import re
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order

KOP = {
    "nl": (
        "<p>Bestelling ophalen...</p>",
        "<h1>Bestelling niet gevonden</h1>",
        "throw new Error('Bestelling niet gevonden')",
        "<span>Bedankt voor je beoordeling!</span>",
        "'Bestelling %(nummer)s'.split('%(nummer)s').join(order.order_number)",
        'Status:<strong x-text="order.status_label">',
        '<p class="tl-detail">Je pakje is onderweg met PostNL.</p>',
        "'Track & trace: %(code)s'.split('%(code)s').join(order.verzending.track_trace_code)",
        'rel="noopener">Volg bij PostNL</a>',
        '<span class="order-label">Besteloverzicht</span>',
        "<span>Totaal</span>",
    ),
    "en": (
        "<p>Loading your order...</p>",
        "<h1>Order not found</h1>",
        "throw new Error('Order not found')",
        "'Order %(nummer)s'.split('%(nummer)s')",
        '<p class="tl-detail">Your parcel is on its way with PostNL.</p>',
        'rel="noopener">Track with PostNL</a>',
        '<span class="order-label">Order summary</span>',
        "<span>Total</span>",
    ),
    "de": (
        "'Sendungsverfolgung: %(code)s'.split('%(code)s')",
        "<span>Danke für deine Bewertung!</span>",
        '<span class="order-label">Bestellübersicht</span>',
    ),
    "fr": (
        'Statut :<strong x-text="order.status_label">',
        "<h1>Commande introuvable</h1>",
    ),
}

ONDERKANT = {
    "nl": (
        "'Afhalen op %(datum)s'.split('%(datum)s').join(formatDate(order.pickup_date))",
        '<p class="of-label">Bezorging</p>',
        '<p class="of-detail">Je bestelling wordt bezorgd.</p>',
        ':href="order.herroepen.url">Herroepen</a>',
        "De bedenktijd is voorbij, neem contact op met de bakkerij.</p>",
        '<p class="status-note">Vragen over je bestelling? Neem contact met ons op.</p>',
        'class="btn btn-primary">Terug naar de winkel</a>',
    ),
    "en": (
        "'Collect on %(datum)s'.split('%(datum)s')",
        '<p class="of-label">Delivery</p>',
        '<p class="of-detail">Your order will be delivered.</p>',
        ':href="order.herroepen.url">Withdraw from the purchase</a>',
        '<p class="status-note">Questions about your order? Get in touch with us.</p>',
    ),
    "de": (
        "'Abholung am %(datum)s'.split('%(datum)s')",
        ':href="order.herroepen.url">Kauf widerrufen</a>',
    ),
    "fr": (
        "Le délai de rétractation est écoulé, contactez la boulangerie.</p>",
        '<p class="status-note">Des questions sur votre commande ? Contactez-nous.</p>',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BestelstatusLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.50"),
        )
        self.token = self.order.set_tracking_token()
        self.order.save()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(f"/bestelling/{self.token}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        html = re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))
        for code, teken in (("\\u0027", "'"), ("\\u0026", "&"), ("\\u002D", "-"), ("&#x27;", "'")):
            html = html.replace(code, teken)
        return html

    def test_bovenkant_volgt_de_paginataal(self) -> None:
        for language, regels in KOP.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_titel_en_bedragen_in_de_paginataal(self) -> None:
        nummer = self.order.order_number
        self.assertIn(f"<title>Order {nummer} ", self.html("en"))
        self.assertIn(f"<title>Bestelling {nummer} ", self.html("nl"))
        self.assertIn(
            "(window.WinkelBedrag && WinkelBedrag.vreemd(amount)) || new Intl", self.html("de")
        )

    def test_onderkant_volgt_de_paginataal(self) -> None:
        for language, regels in ONDERKANT.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_datum_buiten_nl_via_intl_en_nl_met_vaste_namen(self) -> None:
        html = self.html("en")
        self.assertIn("if (taal !== 'nl' && window.Intl)", html)
        self.assertIn("taal === 'en' ? 'en-GB' : taal", html)
        self.assertIn("const days = ['zondag','maandag'", html)
