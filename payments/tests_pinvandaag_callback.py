"""De callback-ingang van Pin Vandaag, door de echte kassa en de echte view (PV_6a).

De pin start via ``/api/pin/start/`` met de echte stekker; de nagebootste Pin Vandaag
"stuurt" de callback, die hier wordt afgeleverd zoals Pin Vandaag dat zou doen. Alles
verzonnen.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings
from django.urls import resolve

from core.middleware import TenantRoutingMiddleware
from kassa.tests_pin_ccv import CcvKassaFixture
from payments.models import Payment, TenantPaymentSettings
from payments.pinvandaag_fake import FakePinVandaag
from payments.terminal_provider_pinvandaag import CALLBACK_PATH

_SLEUTEL = "pv-nepsleutel-voor-de-callback"  # noqa: S105
_PV_TRANSPORT = "payments.pinvandaag_client.requests_transport"
_TERMINAL = "PV-TERM-1"


@override_settings(PINVANDAAG_LIVE_ALLOWED=True)
class PinVandaagKassaFixture(CcvKassaFixture):
    """De kassa-opzet van CCV, met een Pin Vandaag-terminal en de nagebootste Pin Vandaag."""

    https = True

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        self.terminal.provider = "pinvandaag"
        self.terminal.mollie_terminal_id = _TERMINAL
        self.terminal.save(update_fields=["provider", "mollie_terminal_id"])
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(pinvandaag_api_key=_SLEUTEL)
        self.pv = FakePinVandaag(api_key=_SLEUTEL, terminals={_TERMINAL})
        self.pv.next_pending_reads = 99
        patcher = patch(_PV_TRANSPORT, self.pv)
        patcher.start()
        self.addCleanup(patcher.stop)

    def pv_gestart(self, bedrag: str) -> Payment:
        resp = self.start(bedrag)
        self.assertEqual(resp.status_code, 200, resp.content)
        payment = Payment.objects.get(order_id=resp.json()["order_id"], method="pointofsale")
        self.assertEqual(payment.pos_provider, "pinvandaag")
        self.assertTrue(payment.pos_reference)
        return payment

    def lever_af(self, url: str, body: Any = None, **extra: Any) -> Any:
        pad = url.split("://", 1)[-1].split("/", 1)[-1]
        return self.client.post(
            "/" + pad,
            data=json.dumps(body if body is not None else {"status": "success"}),
            content_type="application/json",
            HTTP_HOST=extra.pop("host", self.kassa_host),
            secure=True,
        )


class CallbackIngangTests(PinVandaagKassaFixture):
    def test_route_ligt_op_het_afgesproken_pad(self) -> None:
        match = resolve(f"{CALLBACK_PATH}{'a' * 43}/", urlconf="kassa.urls")
        self.assertEqual(match.url_name, "payments-pinvandaag-callback")

    def test_callback_laat_de_betaling_landen_via_de_eigen_statusvraag(self) -> None:
        payment = self.pv_gestart("9.00")
        transactie = self.pv.get(payment.pos_reference)
        self.assertTrue(transactie.callback_url.startswith(f"https://{self.kassa_host}"))
        self.pv.finish(transactie.transaction_id, "success")
        statusvragen = sum(1 for pad, _ in self.pv.calls if pad.endswith("/status"))

        resp = self.lever_af(transactie.callback_url)

        self.assertEqual(resp.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertEqual(
            sum(1 for pad, _ in self.pv.calls if pad.endswith("/status")), statusvragen + 1
        )

    def test_body_wordt_niet_geloofd(self) -> None:
        """Een callback die "success" zegt terwijl de terminal nog loopt, verandert niets."""
        payment = self.pv_gestart("9.00")
        transactie = self.pv.get(payment.pos_reference)

        resp = self.lever_af(
            transactie.callback_url, {"status": "success", "transactionId": "iets-anders"}
        )

        self.assertEqual(resp.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    def test_onbekend_of_verkeerd_geheim_is_404_zonder_statusvraag(self) -> None:
        payment = self.pv_gestart("9.00")
        aanroepen = len(self.pv.calls)
        for geheim in ("x" * 43, "kort", "y" * 200):
            with self.subTest(geheim=geheim):
                resp = self.client.post(
                    f"{CALLBACK_PATH}{geheim}/",
                    data="{}",
                    content_type="application/json",
                    HTTP_HOST=self.kassa_host,
                    secure=True,
                )
                self.assertEqual(resp.status_code, 404)
        self.assertEqual(len(self.pv.calls), aanroepen)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    def test_tweede_callback_na_de_uitkomst_is_onschuldig(self) -> None:
        payment = self.pv_gestart("9.00")
        transactie = self.pv.get(payment.pos_reference)
        self.pv.finish(transactie.transaction_id, "success")

        self.assertEqual(self.lever_af(transactie.callback_url).status_code, 200)
        self.assertEqual(self.lever_af(transactie.callback_url).status_code, 200)

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

    def test_callback_op_de_kassa_van_een_andere_bakkerij_doet_niets(self) -> None:
        self.other_tenant.domain = "anderebakkerij.nl"
        self.other_tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()
        self.addCleanup(TenantRoutingMiddleware.invalidate_cache)
        payment = self.pv_gestart("9.00")
        transactie = self.pv.get(payment.pos_reference)
        self.pv.finish(transactie.transaction_id, "success")

        resp = self.lever_af(transactie.callback_url, host="kassa.anderebakkerij.nl")

        self.assertEqual(resp.status_code, 404)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    def test_alleen_post(self) -> None:
        payment = self.pv_gestart("9.00")
        transactie = self.pv.get(payment.pos_reference)
        pad = "/" + transactie.callback_url.split("://", 1)[-1].split("/", 1)[-1]
        resp = self.client.get(pad, HTTP_HOST=self.kassa_host, secure=True)
        self.assertEqual(resp.status_code, 405)

    def test_geheim_staat_niet_in_de_log(self) -> None:
        payment = self.pv_gestart("9.00")
        transactie = self.pv.get(payment.pos_reference)
        geheim = transactie.callback_url.rstrip("/").rsplit("/", 1)[-1]
        self.pv.finish(transactie.transaction_id, "success")
        with self.assertLogs("payments", "INFO") as log:
            self.lever_af(transactie.callback_url)
        self.assertNotIn(geheim, "\n".join(log.output))

    @override_settings(RATELIMIT_ENABLE=True)
    def test_snelheidsgrens(self) -> None:
        geweigerd = 0
        for _ in range(125):
            resp = self.client.post(
                f"{CALLBACK_PATH}{'z' * 43}/",
                data="{}",
                content_type="application/json",
                HTTP_HOST=self.kassa_host,
                secure=True,
            )
            geweigerd += resp.status_code == 429 or resp.status_code == 403
        self.assertGreater(geweigerd, 0)
