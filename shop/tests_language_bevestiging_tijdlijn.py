"""Tijdlijn, agendalink, contactblok en knoppen van de bevestigingspagina (tekstbatch 81T003)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation

AFHAALDATUM = date(2099, 5, 7)  # een donderdag; vaste datum, geen live klok

REGELS = {
    "nl": (
        '<span class="confirmation-card-label">Wat gebeurt er nu</span>',
        '<p class="tl-label">Bestelling ontvangen</p>',
        "Ophalen op donderdag 7 mei",
        "Bij Winkel Zuid",
        "Zet in je agenda",
        "Vragen over je bestelling?",
        ">Terug naar de winkel</a>",
        "Bestel opnieuw",
    ),
    "en": (
        '<span class="confirmation-card-label">What happens next</span>',
        '<p class="tl-label">Order received</p>',
        "Your order is confirmed",
        "Collection on Thursday 7 May",
        "At Winkel Zuid",
        "Add to your calendar",
        "Questions about your order?",
        ">Back to the shop</a>",
        "Order again",
    ),
    "de": (
        "Wie geht es weiter",
        "Abholung am Donnerstag, 7. Mai",  # komma en punt (76T018)
        "Bei Winkel Zuid",
        "Erneut bestellen",
    ),
    "fr": (
        "Et maintenant",
        "Retrait le jeudi 7 mai",
        "À Winkel Zuid",
        "Des questions sur votre commande ?",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BevestigingTijdlijnLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save()
        cache.clear()

    def html(self, language: str, **kwargs: object) -> str:
        velden: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": AFHAALDATUM,
            "order_date": timezone.now(),
            "total": Decimal("4.50"),
            "billing_name": "Anna de Vries",
            "billing_email": "anna@example.com",
        }
        velden.update(kwargs)
        order = Order.objects.create(**velden)
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(f"/bevestiging/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return re.sub(r"[ \t\r\n]+", " ", response.content.decode())

    def test_tijdlijn_en_knoppen_volgen_de_taal(self) -> None:
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Zuid", address="X 1"
        )
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language, pickup_location=locatie)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_bezorging_en_locatienaam_wordt_ge_escaped(self) -> None:
        html = self.html(
            "en",
            fulfilment_type="delivery",
            pickup_date=timezone.localdate() + timedelta(days=3),
            shipping_address_1="Laan 1",
            shipping_postcode="1234 AB",
            shipping_city="Zwolle",
        )
        self.assertIn('<p class="tl-label">Delivery</p>', html)
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="<b>X</b>", address="Y")
        html = self.html("en", pickup_location=locatie)
        self.assertIn("At &lt;b&gt;X&lt;/b&gt;", html)
