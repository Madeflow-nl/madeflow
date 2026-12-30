"""Pagina /herroepen/ (herroepingsknop COMMIT_10)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.http import Http404
from django.test import RequestFactory
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import TwoTenantTestCase
from orders.models import Order
from shop.views.herroepen import herroepen


class HerroepenPaginaTests(TwoTenantTestCase):
    def _get(self, query: str = "", host: str | None = None) -> object:
        return self.client.get(f"/herroepen/{query}", HTTP_HOST=host or self.TENANT_DOMAIN)

    def setUp(self) -> None:
        super().setUp()
        self.client.logout()

    def test_pagina_met_twee_stappen(self) -> None:
        resp = self._get()
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        for tekst in ("Bestelling herroepen", "Verder", "Herroeping bevestigen", "herroepen.js"):
            self.assertContains(resp, tekst)  # type: ignore[arg-type]

    def test_zonder_tenant_404(self) -> None:
        verzoek = RequestFactory().get("/herroepen/")
        with self.assertRaises(Http404):
            herroepen(verzoek)

    def test_bestelnummer_uit_link_escaped(self) -> None:
        resp = self._get("?bestelling=%3Cscript%3Ealert(1)%3C/script%3E")
        self.assertNotContains(resp, "<script>alert(1)")  # type: ignore[arg-type]
        self.assertContains(resp, "&lt;script&gt;alert(1)")  # type: ignore[arg-type]
        resp = self._get("?bestelling=KRS-2026-0042")
        self.assertContains(resp, 'value="KRS-2026-0042"')  # type: ignore[arg-type]

    def test_te_lang_nummer_niet_voorgevuld(self) -> None:
        resp = self._get("?bestelling=" + "9" * 40)
        self.assertNotContains(resp, "9" * 40)  # type: ignore[arg-type]

    def test_geen_orderdata_in_de_html(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("12.34"),
            fulfilment_type="delivery",
            shipping_method="pakket",
        )
        resp = self._get(f"?bestelling={order.order_number}")
        self.assertNotContains(resp, "12,34")  # type: ignore[arg-type]
        self.assertNotContains(resp, self.customer.email)  # type: ignore[arg-type]

    def test_ingelogde_klant_voorgevuld(self) -> None:
        user = User.objects.create_user(username="klant", password="x-Wachtwoord-9")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        self.client.force_login(user)
        resp = self._get()
        self.assertContains(resp, f'value="{self.customer.email}"')  # type: ignore[arg-type]
        self.assertContains(resp, f'value="{self.customer.name}"')  # type: ignore[arg-type]

    def test_klant_van_andere_bakker_niet_voorgevuld(self) -> None:
        user = User.objects.create_user(username="klant2", password="x-Wachtwoord-9")
        CustomerAccount.objects.create(
            user=user, customer=self.other_customer, tenant=self.other_tenant
        )
        self.client.force_login(user)
        resp = self._get()
        self.assertNotContains(resp, self.other_customer.email)  # type: ignore[arg-type]
