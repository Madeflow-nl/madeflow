"""HTTP-rand van de cadeauquote: juiste host, geen persoonsgegevens, geen mutatie."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import Client
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftGrant
from gifts.services.credentials import make_gift_token
from gifts.services.links import last_order_day
from gifts.tests_services_quote import make_gift_setup
from orders.models import Order


class GiftQuoteHttpTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.grant = make_gift_setup(self.tenant, self.vat_laag, self.price_category)
        self.browser = Client(HTTP_HOST=self.tenant.get_shop_domain())

    def _post(self, payload: dict[str, Any], browser: Client | None = None) -> Any:
        return (browser or self.browser).post(
            "/cadeau/prijs/", payload, content_type="application/json"
        )

    def test_valid_code_returns_zero_quote_without_personal_data(self) -> None:
        response = self._post({"gift_code": self.grant.code})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["total"], "0.00")
        self.assertEqual(body["lines"][0]["is_gift"], True)
        self.assertEqual(body["product"], "Broodje als cadeautje")
        # Foto van het cadeaubrood voor de checkout; leeg zonder afbeelding.
        self.assertEqual(body["image"], "")
        # Zelfde "tot en met"-dag als in de cadeaumail: de laatste hele dag.
        self.assertEqual(body["valid_until"], last_order_day(self.grant.expires_at).isoformat())
        raw = response.content.decode()
        for secret in ("sam@example.com", self.grant.code, "grant", "order"):
            self.assertNotIn(secret, raw)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(Order.objects.exists())
        self.assertIsNone(GiftGrant.objects.get(pk=self.grant.pk).order_id)

    def test_invalid_code_and_foreign_host_fail_neutrally(self) -> None:
        response = self._post({"gift_code": "2222-3333"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["reason"], "invalid")
        other = Client(HTTP_HOST=self.other_tenant.get_shop_domain())
        response = self._post({"gift_code": self.grant.code}, other)
        self.assertEqual(response.status_code, 400)

    def test_gift_product_id_in_payload_is_refused(self) -> None:
        response = self._post(
            {
                "gift_code": self.grant.code,
                "lines": [{"product_id": self.grant.product_id, "quantity": 1}],
            }
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["reason"], "extra")


class GiftQuoteContactPrefillTests(FrozenTimeMixin, TwoTenantTestCase):
    """Voorinvulling van de checkout: alleen de checkouttoken bewijst de mailbox."""

    def setUp(self) -> None:
        super().setUp()
        self.grant = make_gift_setup(self.tenant, self.vat_laag, self.price_category)
        self.grant.first_name = "Sam"
        self.grant.save(update_fields=["first_name"])
        self.token = make_gift_token(self.tenant, self.grant.pk, purpose="checkout")
        self.browser = Client(HTTP_HOST=self.tenant.get_shop_domain())

    def _post(self, payload: dict[str, Any], browser: Client | None = None) -> Any:
        return (browser or self.browser).post(
            "/cadeau/prijs/", payload, content_type="application/json"
        )

    def test_checkout_token_returns_email_and_first_name_no_store(self) -> None:
        response = self._post({"gift_token": self.token})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["contact"], {"email": "sam@example.com", "first_name": "Sam"}
        )
        self.assertIn("no-store", response["Cache-Control"])

    def test_token_without_first_name_gives_only_email(self) -> None:
        self.grant.first_name = ""
        self.grant.save(update_fields=["first_name"])
        body = self._post({"gift_token": self.token}).json()
        self.assertEqual(body["contact"], {"email": "sam@example.com", "first_name": ""})

    def test_typed_code_never_returns_personal_data(self) -> None:
        response = self._post({"gift_code": self.grant.code})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("contact", response.json())
        raw = response.content.decode()
        self.assertNotIn("sam@example.com", raw)
        self.assertNotIn("Sam", raw)

    def test_other_purpose_and_other_tenant_give_nothing(self) -> None:
        share = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        response = self._post({"gift_token": share})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("sam@example.com", response.content.decode())
        other = Client(HTTP_HOST=self.other_tenant.get_shop_domain())
        response = self._post({"gift_token": self.token}, other)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("sam@example.com", response.content.decode())

    def test_expired_token_gives_nothing(self) -> None:
        with patch("django.utils.timezone.now", return_value=self.grant.expires_at):
            response = self._post({"gift_token": self.token})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["reason"], "invalid")
        self.assertNotIn("sam@example.com", response.content.decode())

    def test_used_grant_gives_nothing(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now() + timedelta(days=1),
            total=Decimal("0.00"),
        )
        GiftGrant.objects.filter(tenant=self.tenant, pk=self.grant.pk).update(order=order)
        response = self._post({"gift_token": self.token})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["reason"], "used")
        self.assertNotIn("sam@example.com", response.content.decode())
