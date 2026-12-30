"""Terugkeerpagina na iDEAL bij de machtiging in de taal van de bezoeker (tekstbatch 61T023)."""

from __future__ import annotations

import re
from decimal import Decimal

from django.conf import settings
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from payments.models import DirectDebitMandate, Payment
from recurring_orders.services.mandate_invite import make_mandate_return_token


@override_settings(ROOT_URLCONF="shop.urls")
class ResultaatMachtigingTaalTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("17.44"),
        )
        self.payment = Payment.objects.create(
            order=order, amount=Decimal("17.44"), status="paid", mollie_payment_id="tr_taal1"
        )
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant, customer=self.customer, first_payment=self.payment
        )

    def _tekst(self, taal: str, status: str = "paid") -> str:
        Payment.objects.filter(pk=self.payment.pk).update(status=status)
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get(
            f"/herhaling/bevestigd/{make_mandate_return_token(self.mandate)}/",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(response.status_code, 200)
        return re.sub(r"[ \t\n]+", " ", response.content.decode())

    def test_gelukt_in_vier_talen(self) -> None:
        en = self._tekst("en")
        self.assertIn("<title> Your recurring order is set up - Default </title>", en)
        self.assertIn("the amount will be debited automatically.", en)
        self.assertIn(">To the webshop</a>", en)
        self.assertIn("Deine wiederkehrende Bestellung steht", self._tekst("de"))
        self.assertIn("Vous n’avez plus rien à faire.", self._tekst("fr"))

    def test_mislukt_in_vier_talen(self) -> None:
        self.assertIn(
            "Nothing has been debited. Feel free to try again.", self._tekst("en", "failed")
        )
        self.assertIn("Die Zahlung hat nicht geklappt", self._tekst("de", "failed"))
        self.assertIn("Le paiement n’a pas abouti", self._tekst("fr", "failed"))

    def test_nl_ongewijzigd(self) -> None:
        gelukt = self._tekst("nl")
        self.assertIn("<title> Je vaste bestelling staat - Default </title>", gelukt)
        self.assertIn(
            "Je hoeft verder niets te doen. Je bestelling staat voortaan klaar en het "
            "bedrag wordt automatisch afgeschreven.",
            gelukt,
        )
        self.assertIn(">Naar de webshop</a>", gelukt)
        mislukt = self._tekst("nl", "failed")
        self.assertIn("De betaling is niet gelukt", mislukt)
        self.assertIn("Er is niets afgeschreven. Probeer het gerust nog een keer.", mislukt)
