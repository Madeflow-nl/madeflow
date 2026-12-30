"""Betaling niet afgerond, bestelling niet gevonden en bitcoinregel in vier talen (81T013)."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, override_settings
from django.utils import timezone, translation

from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine
from payments.models import Payment

AFGEBROKEN = {
    "nl": (
        "<title>Betaling niet afgerond - ",
        '<h1 class="status-title">Betaling niet afgerond</h1>',
        "Je hebt de betaling nog niet afgerond. Je bestelling staat klaar - je kunt de betaling",
        ">Betaling voltooien</button>",
        ">Terug naar de winkel</a>",
    ),
    "en": (
        "<title>Payment not completed - ",
        "You haven’t completed the payment yet. Your order is ready",
        ">Complete payment</button>",
        ">Back to the shop</a>",
    ),
    "de": ("Zahlung nicht abgeschlossen</h1>", ">Zahlung abschließen</button>"),
    "fr": ("Paiement non finalisé</h1>", ">Finaliser le paiement</button>"),
}
NIET_GEVONDEN = {
    "nl": ("<title>Bestelling niet gevonden | ", "<h1>Deze link is niet meer geldig</h1>"),
    "en": ("<title>Order not found | ", "Do you have a question about your order? Please"),
    "de": ("<h1>Dieser Link ist nicht mehr gültig</h1>", ">Zum Shop</a>"),
    "fr": ("<h1>Ce lien n’est plus valide</h1>", "Contactez la boulangerie."),
}
BITCOIN = {
    "nl": ("Rechtstreeks aan de bakker", "On-chain of via Lightning"),
    "en": ("Directly to the baker", "On-chain or via Lightning"),
    "de": ("Direkt an den Bäcker", "On-Chain oder über Lightning"),
    "fr": ("Directement au boulanger", "On-chain ou via Lightning"),
}


def _plat(html: str) -> str:
    html = " ".join(html.split())
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


@override_settings(ALLOWED_HOSTS=["*"])
class BetalingNietAfgerondTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def _order(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "pending",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate() + timedelta(days=3),
            "total": Decimal("4.50"),
        }
        data.update(velden)
        return Order.objects.create(**data)

    def _get(self, pad: str, taal: str, status: int = 200) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get(pad, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, status)
        return _plat(response.content.decode())

    @mock.patch("shop.views.status.PaymentService")
    def test_afgebroken_betaling_in_vier_talen(self, service: mock.MagicMock) -> None:
        order = self._order()
        token = order.set_tracking_token()
        order.save()
        betaling = Payment.objects.create(
            order=order, mollie_payment_id="tr_open", amount=Decimal("4.50"), status="pending"
        )
        service.return_value.process_webhook.return_value = betaling
        for taal, regels in AFGEBROKEN.items():
            html = self._get(f"/betaling/terug/{token}/", taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_onbekende_link_in_vier_talen(self) -> None:
        for taal, regels in NIET_GEVONDEN.items():
            html = self._get("/betaling/terug/onbekend/", taal, status=404)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_persoonlijke_tekst_op_de_bevestiging(self) -> None:
        order = self._order(status="processing", payment_method="cod")
        OrderLine.objects.create(
            order=order, line_description="Taart", quantity=1, unit_price=1, custom_text="Hoera"
        )
        de = self._get(f"/bevestiging/{order.tracking_token}/", "de")
        self.assertIn('<small class="ci-custom-text">Text: Hoera</small>', de)
        nl = self._get(f"/bevestiging/{order.tracking_token}/", "nl")
        self.assertIn('<small class="ci-custom-text">Tekst: Hoera</small>', nl)


class BitcoinRegelTalenTests(SimpleTestCase):
    def test_bitcoinregel_in_vier_talen(self) -> None:
        for taal, (label, sub) in BITCOIN.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string("webshop/includes/_bitcoin_trust.html", {})
                self.assertIn(f'<div class="pay-trust-label">{label}</div>', html)
                self.assertIn(f'<div class="pay-trust-sub">{sub}</div>', html)
