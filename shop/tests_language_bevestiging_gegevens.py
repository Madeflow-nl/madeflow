"""Gegevens- en betaalkaart van de bevestigingspagina in vier talen (tekstbatch 81T002)."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation

REGELS = {
    "nl": (
        '<span class="cd-label">Naam</span>',
        '<span class="cd-label">Telefoon</span>',
        "Klopt er iets niet?",
        ">Neem contact op</a>",
        '<span class="cd-value">Betaal bij afhalen</span>',
        "Neem contant geld of een pinpas mee naar Winkel Zuid.",
    ),
    "en": (
        '<span class="cd-label">Name</span>',
        '<span class="cd-label">Phone</span>',
        '<span class="cd-label">Collection</span>',
        "Something not right?",
        '<span class="confirmation-card-label">Payment</span>',
        "Bring cash or a debit card to Winkel Zuid.",
    ),
    "de": (
        '<span class="cd-label">Zahlungsart</span>',
        "Bring Bargeld oder eine Bankkarte mit zu Winkel Zuid.",
    ),
    "fr": (
        "Quelque chose ne va pas ?",
        "Apportez des espèces ou une carte bancaire à Winkel Zuid.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BevestigingGegevensLanguageTests(TwoTenantTestCase):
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
            "pickup_date": timezone.localdate() + timedelta(days=3),
            "order_date": timezone.now(),
            "total": Decimal("4.50"),
            "billing_name": "Anna de Vries",
            "billing_email": "anna@example.com",
            "billing_phone": "0612345678",
        }
        velden.update(kwargs)
        order = Order.objects.create(**velden)
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(f"/bevestiging/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return re.sub(r"[ \t\r\n]+", " ", response.content.decode())

    def test_kaarten_volgen_de_taal(self) -> None:
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Zuid", address="X 1"
        )
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language, pickup_location=locatie)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_zonder_locatie_hele_zin_zonder_spatie_voor_de_punt(self) -> None:
        html = self.html("nl")
        self.assertIn("Neem contant geld of een pinpas mee.", html)
        self.assertNotIn("mee .", html)
