"""Betaallinks en factuurbetaling volgen de documentcontext (COMMIT_81).

Mollie payment links kennen geen `locale` (payments/language.py, COMMIT_79): de body
blijft exact gelijk, de ordertaal of factuurtaal wordt wel getoetst. Onze eigen
tussenpagina voor de factuur (`/betaal/f/<token>/`) en de doorstuurpagina renderen in de
factuurtaal, los van de taal van de bezoeker.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.shortcuts import render as django_render
from django.test import Client, override_settings
from django.utils import timezone, translation

from core.test_base import TwoTenantTestCase
from orders.models import Invoice, Order
from orders.services.invoice_email import create_invoice_payment_link
from orders.services.order_payment_link import create_order_payment_link

_MOLLIE_OK = {
    "id": "pl_lang",
    "_links": {"paymentLink": {"href": "https://paymentlink.mollie.com/lang"}},
}


def _body(mock_cls: MagicMock) -> dict[str, Any]:
    client = mock_cls.return_value
    client.payment_links.create.assert_called_once()
    return dict(client.payment_links.create.call_args.args[0])


@override_settings(ALLOWED_HOSTS=["*"], MOLLIE_API_KEY="test_key_123")
class PaymentLinkLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        # Betaallink alleen met de eigen Mollie-sleutel van de bakkerij (v2.143, via feature).
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])

    def order(self, language: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="not_paid",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal("42.50"),
            language=language,
        )

    def invoice(self, language: str, number: str) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 8, 9),
            total_excl_vat=Decimal("87.50"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("87.50"),
            language=language,
        )

    def link_body(self, maker: Any, source: Any) -> dict[str, Any]:
        with patch("mollie.api.client.Client") as mock_cls:
            mock_cls.return_value.payment_links.create.return_value = _MOLLIE_OK
            self.assertEqual(maker(source), "https://paymentlink.mollie.com/lang")
            return _body(mock_cls)

    def test_order_link_fr_sends_exactly_the_dutch_body_without_locale(self) -> None:
        dutch = self.link_body(create_order_payment_link, self.order("nl"))
        french = self.link_body(create_order_payment_link, self.order("fr"))
        self.assertNotIn("locale", french)
        dutch.pop("expiresAt")
        french.pop("expiresAt")
        dutch.pop("description")
        french.pop("description")
        self.assertEqual(french, dutch)
        self.assertEqual(french["amount"], {"currency": "EUR", "value": "42.50"})

    def test_invoice_link_de_sends_no_locale_and_same_amount(self) -> None:
        body = self.link_body(create_invoice_payment_link, self.invoice("de", "MF-2026-0801"))
        self.assertNotIn("locale", body)
        self.assertEqual(body["amount"], {"currency": "EUR", "value": "87.50"})
        self.assertEqual(body["description"], "Factuur MF-2026-0801")

    def test_unknown_document_language_makes_no_link_and_no_call(self) -> None:
        order = self.order("fr")
        order.language = "es"  # niet opslaanbaar (databaseregel); alleen in geheugen
        invoice = self.invoice("de", "MF-2026-0802")
        invoice.language = "es"
        pairs: list[tuple[Any, Any]] = [
            (create_order_payment_link, order),
            (create_invoice_payment_link, invoice),
        ]
        for maker, source in pairs:
            with self.subTest(maker=maker.__name__), patch("mollie.api.client.Client") as mock_cls:
                self.assertIsNone(maker(source))
                mock_cls.assert_not_called()

    def test_invoice_pay_page_renders_in_invoice_language_not_visitor_language(self) -> None:
        invoice = self.invoice("de", "MF-2026-0803")
        invoice.payment_link_url = "https://payment-link.mollie.com/payment/de/"
        invoice.save(update_fields=["payment_link_url"])
        seen: list[str | None] = []

        def spy(*args: Any, **kwargs: Any) -> Any:
            seen.append(translation.get_language())
            return django_render(*args, **kwargs)

        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        url = f"/betaal/f/{invoice.pay_token}/"
        with patch("shop.views.invoice_pay.render", side_effect=spy):
            page = client.get(url, HTTP_HOST=self.TENANT_DOMAIN)
            redirect = client.post(url, {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(redirect.status_code, 200)
        self.assertIn("https://payment-link.mollie.com/payment/de/", redirect.content.decode())
        self.assertEqual(seen, ["de", "de"])
        self.assertNotEqual(translation.get_language(), "de")
