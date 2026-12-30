"""Tap to Pay op de handheld via de CCV SoftPOS-app, door de echte kassa (PLAN_KASSA_HANDHELD C17).

Op de fixture van ``tests_pin_ccv``: echte views, echte stekker, de nagebootste CCV als transport.
Het terminal van het toestel is een SoftPOS-installatie. Het bedrag kiest het gedrag van de
nabootsing (5 euro = mislukt, al het andere = gelukt).
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.test import Client, override_settings

from kassa.tests_pin_ccv import CcvKassaFixture
from orders.models import Order
from payments.models import Payment


class SoftposFixture(CcvKassaFixture):
    https = True

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.terminal.softpos = True
        self.terminal.mollie_terminal_id = "SP-0001"
        self.terminal.save(update_fields=["softpos", "mollie_terminal_id"])

    def terug(self, payment: Payment, status: str = "", client: Client | None = None) -> Any:
        vraag: dict[str, Any] = {"order": int(payment.order_id or 0)}
        if status:
            vraag["status"] = status
        return (client or self.client).get(
            "/softpos/terug/", vraag, HTTP_HOST=self.kassa_host, secure=True
        )


class SoftposDichtTests(SoftposFixture):
    """Slot dicht (standaard): geen knop, en de start weigert zonder CCV te bellen."""

    def test_geen_knop_en_geen_start(self) -> None:
        html = self.client.get("/", HTTP_HOST=self.kassa_host, secure=True).content.decode()
        terminals = json.loads(
            html.split('id="kassa-terminals" type="application/json">')[1].split("<")[0]
        )
        self.assertFalse(any(t["softpos"] for t in terminals))

        resp = self.start("7.50")

        self.assertNotEqual(resp.status_code, 200)
        self.assertNotIn("softpos_url", resp.json())
        self.assertNotIn(("POST", "/payment"), self.ccv.requests)


@override_settings(CCV_SOFTPOS_ALLOWED=True)
class SoftposOpenTests(SoftposFixture):
    def test_knop_en_deeplink_naar_de_app(self) -> None:
        html = self.client.get("/", HTTP_HOST=self.kassa_host, secure=True).content.decode()
        self.assertIn("Kaart tegen dit toestel", html)

        resp = self.start("7.50")

        self.assertEqual(resp.status_code, 200, resp.content)
        link = urlsplit(resp.json()["softpos_url"])
        self.assertEqual((link.scheme, link.netloc), ("ccvsoftpos", "transaction"))
        terug = parse_qs(link.query)["callback"][0]
        self.assertEqual(
            terug, f"https://{self.kassa_host}/softpos/terug/?order={resp.json()['order_id']}"
        )

    def test_geslaagd_leest_de_server(self) -> None:
        payment = self.gestart("7.50")

        resp = self.terug(payment, "SUCCEEDED")

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-softpos-state="paid"')
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

    def test_gemanipuleerde_terugkeer_maakt_niets_betaald(self) -> None:
        """status=SUCCEEDED bij een mislukte betaling: de order blijft onbetaald."""
        payment = self.gestart("5.00")

        resp = self.terug(payment, "SUCCEEDED")

        self.assertContains(resp, 'data-softpos-state="failed"')
        payment.refresh_from_db()
        self.assertNotEqual(payment.status, "paid")
        self.assertNotEqual(Order.objects.get(pk=int(payment.order_id or 0)).status, "completed")

    def test_terugkeer_zonder_status(self) -> None:
        payment = self.gestart("7.50")

        self.assertContains(self.terug(payment), 'data-softpos-state="paid"')

    def test_dubbele_terugkeer_en_ander_tabblad_een_keer_betaald(self) -> None:
        payment = self.gestart("7.50")
        tweede = Client()
        tweede.cookies = self.client.cookies

        self.terug(payment, "SUCCEEDED")
        self.terug(payment, "SUCCEEDED")
        self.terug(payment, "SUCCEEDED", client=tweede)

        betaald = Payment.objects.filter(order_id=int(payment.order_id or 0), status="paid")
        self.assertEqual(betaald.count(), 1)

    def test_tweede_tik_tijdens_lopende_betaling_geen_tweede_betaling(self) -> None:
        sleutel = "5f0c6a2e-8d1b-4c35-9a77-2b1e0c9d4f11"
        eerste = self.start("9.00", sleutel)
        self.start("9.00", sleutel)

        self.assertEqual(eerste.status_code, 200, eerste.content)
        betalingen = Payment.objects.filter(method="pointofsale", pos_provider="ccv")
        self.assertEqual(betalingen.count(), 1)

    def test_terugkeer_van_een_andere_bakkerij_bestaat_niet(self) -> None:
        payment = self.gestart("7.50")
        Order.objects.filter(pk=int(payment.order_id or 0)).update(tenant=self.other_tenant)

        self.assertEqual(self.terug(payment).status_code, 404)

    def test_zonder_inloggen_geen_uitkomst(self) -> None:
        payment = self.gestart("7.50")

        resp = self.terug(payment, client=Client())

        self.assertEqual(resp.status_code, 302)
