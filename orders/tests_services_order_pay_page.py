"""Tests voor orders.services.order_pay_page (betaal-alsnog-link in de mail).

De URL moet zonder request-context en zonder externe call te bouwen zijn: de
mail-queue-renderer mag geen netwerk op en de herinneringen draaien in een cron.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.order_pay_page import build_order_pay_url


class OrderPayUrlTests(MadeFlowTestCase):
    """De link wijst naar de pagina met de knop, op de eigen shop-host."""

    def _order(self, **kwargs: object) -> Order:
        veld: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "order_number": "MF-2026-0900",
            "order_date": timezone.now(),
            "total": Decimal("12.00"),
            "total_tax": Decimal("1.08"),
            "status": "pending",
            "tracking_token": uuid.uuid4(),
        }
        veld.update(kwargs)
        return Order.objects.create(**veld)

    def test_url_gebruikt_eigen_shop_domein(self) -> None:
        self.tenant.domain = "bestellen.testbakker.nl"
        self.tenant.save(update_fields=["domain"])
        order = self._order()

        self.assertEqual(
            build_order_pay_url(order),
            f"https://bestellen.testbakker.nl/betaling/mislukt/{order.tracking_token}/",
        )

    def test_url_zonder_eigen_domein_valt_terug_op_shop_subdomein(self) -> None:
        """Zonder eigen domein blijft de link werken; hij mag niet leeg zijn.

        Regressie: een eigen ``if tenant.domain``-guard gaf hier een lege string
        of de backoffice-host, en daar bestaat de route niet.
        """
        self.tenant.domain = ""
        self.tenant.save(update_fields=["domain"])
        order = self._order()

        url = build_order_pay_url(order)

        self.assertTrue(url.startswith("https://"), f"Geen absolute URL: {url!r}")
        self.assertIn(self.tenant.get_shop_domain(), url)

    def test_url_is_absoluut(self) -> None:
        """Een relatief pad gaat in een mailclient nergens heen."""
        order = self._order()

        self.assertTrue(build_order_pay_url(order).startswith("https://"))

    def test_url_wijst_niet_naar_het_post_only_endpoint(self) -> None:
        """Guardrail: /betaling/opnieuw/ is POST-only, een mailklik is een GET.

        Die link gaf een kale 405 bij de klant die alsnog wilde betalen. En een
        GET die wel een betaling zou aanmaken, maakt er een bij elke
        mail-prefetch of linkscanner.
        """
        order = self._order()

        self.assertNotIn("/betaling/opnieuw/", build_order_pay_url(order))

    def test_zonder_token_geen_url(self) -> None:
        """Fail-closed: geen token betekent geen knop in de mail.

        ``Order.save()`` vult het token altijd, dus dit kan alleen bij een
        object dat de mail-laag zonder token in handen krijgt. Liever geen knop
        dan een knop naar een URL die op een 404 uitkomt.
        """
        order = self._order()
        order.tracking_token = None

        self.assertEqual(build_order_pay_url(order), "")

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_url_geeft_de_pagina_met_de_knop(self) -> None:
        """De klant landt op een 200 met een formulier naar het retry-endpoint."""
        self.tenant.domain = "bestellen.testbakker.nl"
        self.tenant.save(update_fields=["domain"])
        order = self._order()
        pad = build_order_pay_url(order).removeprefix("https://bestellen.testbakker.nl")

        resp = self.client.get(pad, HTTP_HOST="bestellen.testbakker.nl")

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f"/betaling/opnieuw/{order.tracking_token}/")
