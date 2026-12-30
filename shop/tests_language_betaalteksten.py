"""Teksten van opnieuw betalen en de doorstuurpagina in vier talen (tekstbatch 81T009).

De melding van "Iets aanpassen" in de browser borgt `tests-browser/unit/open-order-pagina.spec.js`.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order


@override_settings(ALLOWED_HOSTS=["*"])
class BetaalteksteLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() + timedelta(days=3),
            total=Decimal("4.50"),
        )
        self.token = self.order.set_tracking_token()
        self.order.save()

    def client_in(self, language: str) -> Client:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        return client

    def post(self, language: str, method: str = "mollie") -> tuple[int, str]:
        response = self.client_in(language).post(
            f"/betaling/opnieuw/{self.token}/", {"method": method}, HTTP_HOST=self.TENANT_DOMAIN
        )
        html = " ".join(response.content.decode().split())
        return response.status_code, re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_onbekende_methode_meldt_in_de_paginataal(self) -> None:
        status, html = self.post("en", method="contant")
        self.assertEqual(status, 400)
        self.assertIn(
            "This payment method is not available right now. Please refresh the page.", html
        )
        status, html = self.post("nl", method="contant")
        self.assertIn("Deze betaalmethode is nu niet beschikbaar. Ververs de pagina.", html)

    def test_al_genoeg_betaald_meldt_in_de_paginataal(self) -> None:
        with patch("shop.views.status.retry_charge_amount", return_value=Decimal("0")):
            status, html = self.post("fr")
        self.assertEqual(status, 409)
        self.assertIn("Cette commande est déjà suffisamment payée.", html)

    def test_doorstuurpagina_volgt_de_paginataal(self) -> None:
        nummer = self.order.order_number
        verwacht = {
            "nl": (
                f"We sturen je door om bestelling {nummer} te betalen. Gebeurt er niets, klik dan",
                ">Ga naar de betaling</a>",
            ),
            "en": (
                f"We are taking you to the payment for order {nummer}. If nothing happens,",
                '<h1 class="status-title">Your payment is ready</h1>',
                ">Go to payment</a>",
            ),
            "de": (
                f"Wir leiten dich weiter, um Bestellung {nummer} zu bezahlen.",
                ">Zur Zahlung</a>",
            ),
        }
        for language, regels in verwacht.items():
            with self.subTest(language=language), patch("shop.views.status.PaymentService") as nep:
                nep.return_value.create_payment.return_value = (
                    None,
                    "https://pay.example.invalid/x",
                )
                status, html = self.post(language)
                self.assertEqual(status, 200)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_mislukt_pagina_titel_en_aanpasknop_in_de_paginataal(self) -> None:
        response = self.client_in("en").get(
            f"/betaling/mislukt/{self.token}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        html = response.content.decode()
        self.assertIn('content="Complete your order', html)
        self.assertIn("Change something in your order</button>", html)
