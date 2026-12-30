"""Ingang Herroepen in footers, account-pagina's, statuspagina en orderkaart (COMMIT_11)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.template import Context, Template
from django.test import RequestFactory, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order

LINK = 'href="/herroepen/"'


class VindbaarheidTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.client.logout()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
        )
        self.token = self.order.set_tracking_token()
        self.order.save()

    def _get(self, pad: str, host: str | None = None) -> str:
        resp = self.client.get(pad, HTTP_HOST=host or self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200, pad)
        return resp.content.decode()

    def test_footer_alleen_bij_bakkerij_met_post(self) -> None:
        self.assertIn(LINK, self._get("/herroepen/"))
        self.assertNotIn(LINK, self._get("/herroepen/", host=self.OTHER_DOMAIN))

    def test_account_paginas_zonder_footer_hebben_de_voetregel(self) -> None:
        for pad in ("/account/login/", "/account/aanmaken/", "/account/wachtwoord-vergeten/"):
            with self.subTest(pad=pad):
                self.assertIn(LINK, self._get(pad))

    @override_settings(ROOT_URLCONF="shop.urls")
    def test_thema_footer(self) -> None:
        verzoek = RequestFactory().get("/")
        verzoek.tenant = self.tenant  # type: ignore[attr-defined]
        html = Template(
            "{% load herroepen %}{% toon_herroepen_link as t %}{% if t %}ja{% endif %}"
        ).render(Context({"request": verzoek}))
        self.assertEqual(html, "ja")
        footer = Template('{% include "webshop/thema/_footer.html" %}').render(
            Context({"request": verzoek, "tenant": self.tenant, "tenant_name": "X"})
        )
        self.assertIn("Bestelling herroepen", footer)

    def test_status_api_geeft_knop(self) -> None:
        with self.assertNumQueries(self._queries_zonder_knop()):
            body = self.client.get(
                f"/api/orders/{self.token}/status/", HTTP_HOST=self.TENANT_DOMAIN
            ).json()
        self.assertEqual(
            body["herroepen"],
            {"open": True, "url": f"/herroepen/?bestelling={self.order.order_number}"},
        )

    def _queries_zonder_knop(self) -> int:
        from unittest.mock import patch

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.get(f"/api/orders/{self.token}/status/", HTTP_HOST=self.TENANT_DOMAIN)
        with (
            patch("orders.services.bedenktijd.herroepen_stand", return_value=None),
            CaptureQueriesContext(connection) as zonder,
        ):
            self.client.get(f"/api/orders/{self.token}/status/", HTTP_HOST=self.TENANT_DOMAIN)
        return len(zonder)

    def test_status_api_afhalen_geen_knop_en_na_termijn_dicht(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            status="completed", delivery_date=date(2020, 1, 6)
        )
        body = self.client.get(
            f"/api/orders/{self.token}/status/", HTTP_HOST=self.TENANT_DOMAIN
        ).json()
        self.assertFalse(body["herroepen"]["open"])
        Order.objects.filter(pk=self.order.pk).update(fulfilment_type="pickup")
        body = self.client.get(
            f"/api/orders/{self.token}/status/", HTTP_HOST=self.TENANT_DOMAIN
        ).json()
        self.assertIsNone(body["herroepen"])

    def test_statuspagina_heeft_knop_en_termijnzin(self) -> None:
        html = self._get(f"/bestelling/{self.token}/")
        self.assertIn("order.herroepen.url", html)
        self.assertIn("De bedenktijd is voorbij, neem contact op met de bakkerij.", html)

    def test_orderkaart_filter(self) -> None:
        sjabloon = Template(
            "{% load herroepen %}{% with s=order|herroepen_stand %}"
            "{% if s.open %}{{ s.url }}{% elif s %}dicht{% else %}geen{% endif %}{% endwith %}"
        )
        self.assertIn("/herroepen/?bestelling=", sjabloon.render(Context({"order": self.order})))
        Order.objects.filter(pk=self.order.pk).update(
            status="completed", delivery_date=date(2020, 1, 6)
        )
        self.order.refresh_from_db()
        self.assertEqual(sjabloon.render(Context({"order": self.order})), "dicht")
        Order.objects.filter(pk=self.order.pk).update(fulfilment_type="pickup")
        self.order.refresh_from_db()
        self.assertEqual(sjabloon.render(Context({"order": self.order})), "geen")
