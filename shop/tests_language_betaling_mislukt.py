"""Pagina "betaling niet gelukt" in vier talen (tekstbatch 81T008)."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from payments.models import Payment

GEWEIGERD = {
    "nl": (
        '<h1 class="status-title">Betaling niet gelukt</h1>',
        "Er is iets misgegaan bij het verwerken van je betaling. Er is geen bedrag afgeschreven.",
        "<p>De betaling is geannuleerd.</p>",
        '<p class="error-code">Bestelling #',
        "Opnieuw betalen</button>",
        'class="btn btn-secondary">Terug naar de winkel</a>',
    ),
    "en": (
        '<h1 class="status-title">Payment unsuccessful</h1>',
        "No money has been taken.",
        "<p>The payment was cancelled.</p>",
        '<p class="error-code">Order #',
        "Pay again</button>",
        'class="btn btn-secondary">Back to the shop</a>',
    ),
    "de": ("<p>Die Zahlung wurde abgebrochen.</p>", "Erneut bezahlen</button>"),
    "fr": ("<p>Le paiement a été annulé.</p>", '<p class="error-code">Commande #'),
}
NOOIT_BETAALD = {
    "nl": ("Je bestelling staat nog open</h1>", "Bestelling afronden</button>"),
    "en": ("Your order is still open</h1>", "Complete your order</button>"),
    "de": ("Deine Bestellung ist noch offen</h1>", "Bestellung abschließen</button>"),
    "fr": ("Votre commande est toujours en attente</h1>", "Terminer la commande</button>"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BetalingMisluktLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def _order(self, **velden: Any) -> tuple[Order, str]:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "pending",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate() + timedelta(days=3),
            "total": Decimal("4.50"),
        }
        data.update(velden)
        order = Order.objects.create(**data)
        token = order.set_tracking_token()
        order.save()
        return order, token

    def html(self, token: str, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(f"/betaling/mislukt/{token}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_geannuleerde_betaling_volgt_de_paginataal(self) -> None:
        order, token = self._order()
        Payment.objects.create(
            order=order, mollie_payment_id="tr_x", amount=Decimal("4.50"), status="cancelled"
        )
        for language, regels in GEWEIGERD.items():
            with self.subTest(language=language):
                html = self.html(token, language)
                for regel in regels:
                    self.assertIn(regel, html)
        self.assertNotIn("Betaling niet gelukt", self.html(token, "en"))

    def test_nooit_betaald_en_dag_voorbij_volgen_de_paginataal(self) -> None:
        _order, token = self._order()
        for language, regels in NOOIT_BETAALD.items():
            with self.subTest(language=language):
                html = self.html(token, language)
                for regel in regels:
                    self.assertIn(regel, html)
        _order, token = self._order(
            pickup_date=timezone.localdate() - timedelta(days=2), created_via="webshop"
        )
        self.assertIn("This order can no longer go ahead</h1>", self.html(token, "en"))
        self.assertIn("Place a new order in the shop.", self.html(token, "en"))
        self.assertIn("Diese Bestellung ist nicht mehr möglich</h1>", self.html(token, "de"))
