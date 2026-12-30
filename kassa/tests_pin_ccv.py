"""Een CCV-pin door de echte kassa-views, tegen de nagebootste CCV (CCV_4c).

De echte stekker, de echte client en de echte views; alleen het transport is de
nabootsing en de klok is van de test. Het bedrag van de verkoop kiest het gedrag van de
simulator. De statuscheck is hier het enige kanaal: notificaties komen in CCV_4f.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.tests_services_pin_sale import _CLIENT, _PinFixtureMixin
from orders.models import Order
from payments.ccv_fake import FakeCcv
from payments.ccv_wire import CcvResponse, CcvTransportError
from payments.models import Payment, PinAttemptEvent, TenantPaymentSettings
from products.models import Product, ProductPrice

_SLEUTEL = "t_nepsleutel-voor-de-kassatest"  # noqa: S105
_TRANSPORT = "payments.ccv_client.requests_transport"
_TIEN_SECONDEN = timedelta(seconds=10)


class AntwoordKwijt:
    """Geeft de opdracht door aan CCV, maar het eerste antwoord op starten komt niet aan."""

    def __init__(self, ccv: FakeCcv) -> None:
        self.ccv = ccv
        self.kwijt = True

    def __call__(self, method: str, url: str, **kwargs: Any) -> CcvResponse:
        antwoord = self.ccv(method, url, **kwargs)
        if self.kwijt and url.endswith("/payment"):
            self.kwijt = False
            raise CcvTransportError("ReadTimeout")
        return antwoord


@override_settings(ALLOWED_HOSTS=["*"])
class CcvKassaFixture(_PinFixtureMixin, TwoTenantTestCase):
    """Kassa met een CCV-terminal, een verzonnen sleutel en de nagebootste CCV als transport."""

    # ``True`` laat de kassa over https lopen; alleen dan geeft de stekker een
    # notificatie-adres mee (CCV levert alleen af op https).
    https = False

    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.terminal.provider = "ccv"
        self.terminal.mollie_terminal_id = "T-0001"
        self.terminal.management_system_id = "MS-0001"
        self.terminal.save(update_fields=["provider", "mollie_terminal_id", "management_system_id"])
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=_SLEUTEL)
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        raw_token = "device-token-ccv"  # noqa: S105
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=cashier,
            device_token_hash=hash_device_token(raw_token),
            selected_terminal=self.terminal,
            label="Balie",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")  # noqa: S106
        self.client.cookies[DEVICE_TOKEN_COOKIE] = raw_token
        self.ccv = FakeCcv(_SLEUTEL, start=datetime(2026, 11, 23, 9, 0, tzinfo=UTC))
        self.hang_in(self.ccv)
        mollie_patcher = patch(_CLIENT)
        mollie = mollie_patcher.start()
        self.addCleanup(mollie_patcher.stop)
        self.addCleanup(lambda: mollie.assert_not_called())

    def hang_in(self, transport: Any) -> None:
        patcher = patch(_TRANSPORT, transport)
        patcher.start()
        self.addCleanup(patcher.stop)

    # --- hulpen -------------------------------------------------------------------------
    def _post(self, path: str, body: Mapping[str, object]) -> Any:
        return self.client.post(
            path,
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
            secure=self.https,
        )

    def start(self, bedrag: str, sleutel: str | None = None) -> Any:
        """Verkoop één product dat inclusief 9% btw precies ``bedrag`` kost."""
        product = Product.objects.create(
            tenant=self.tenant, name=f"Brood {bedrag}", is_active=True, vat_category=self.vat_laag
        )
        zonder_btw = (Decimal(bedrag) / Decimal("1.09")).quantize(Decimal("0.01"))
        ProductPrice.objects.create(product=product, category=self.price_category, price=zonder_btw)
        return self._post(
            "/api/pin/start/",
            {
                "lines": [{"product_id": product.pk, "quantity": 1}],
                "idempotency_key": sleutel or str(uuid4()),
            },
        )

    def gestart(self, bedrag: str) -> Payment:
        resp = self.start(bedrag)
        self.assertEqual(resp.status_code, 200, resp.content)
        payment = Payment.objects.get(order_id=resp.json()["order_id"], method="pointofsale")
        self.assertEqual(payment.amount, Decimal(bedrag))
        self.assertEqual(payment.pos_provider, "ccv")
        self.assertTrue(payment.pos_reference)
        return payment

    def status(self, payment: Payment) -> str:
        resp = self.client.get(
            "/api/pin/status/", {"order_id": int(payment.order_id or 0)}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        payment.refresh_from_db()
        return str(resp.json()["state"])

    def annuleer(self, payment: Payment) -> Any:
        resp = self._post("/api/pin/cancel/", {"order_id": payment.order_id})
        payment.refresh_from_db()
        return resp

    def bestelling(self, payment: Payment) -> Order:
        return Order.objects.get(pk=int(payment.order_id or 0))

    def aanroepen(self, pad: str) -> int:
        return [p for _, p in self.ccv.requests].count(pad)


class CcvPinDoorDeKassaTests(CcvKassaFixture):
    # --- gewone betaling ----------------------------------------------------------------
    def test_gewone_pin_start_wordt_betaald_en_rondt_de_bestelling_af(self) -> None:
        """Dossiercase C1A."""
        payment = self.gestart("20.00")
        self.assertEqual(payment.status, "pending")

        self.assertEqual(self.status(payment), "paid")

        self.assertEqual(payment.status, "paid")
        order = self.bestelling(payment)
        self.assertEqual((order.status, order.payment_method), ("completed", "ccv"))
        self.assertIsNone(payment.mollie_payment_id)

    def test_logboek_volgt_de_pin_en_noemt_ccv(self) -> None:
        payment = self.gestart("20.00")
        self.status(payment)

        regels = list(PinAttemptEvent.objects.filter(payment_id=payment.pk).order_by("pk"))

        self.assertEqual(
            [(r.to_state, r.source) for r in regels],
            [("reserved", "start"), ("on_terminal", "start"), ("paid", "poll")],
        )
        self.assertEqual({r.provider for r in regels[1:]}, {"ccv"})
        self.assertFalse(any(r.unexpected for r in regels))

    # --- mislukt ------------------------------------------------------------------------
    def test_mislukte_pin_boekt_niets_en_daarna_kan_er_weer_gepind_worden(self) -> None:
        """Dossiercases C1E en Q1F."""
        for bedrag in ("5.00", "19.00"):
            with self.subTest(bedrag=bedrag):
                payment = self.gestart(bedrag)

                self.assertEqual(self.status(payment), "failed")

                self.assertEqual(payment.status, "failed")
                self.assertIsNone(payment.paid_at)
                self.assertNotEqual(self.bestelling(payment).status, "completed")
        self.assertEqual(self.status(self.gestart("20.00")), "paid")

    def test_bezette_terminal_geeft_een_nette_melding_en_geen_levende_pin(self) -> None:
        with self.assertLogs("payments", "WARNING"):
            resp = self.start("4.00")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("nog bezig", resp.json()["detail"])
        payment = Payment.objects.get(method="pointofsale")
        self.assertEqual(payment.status, "failed")
        self.assertEqual(self.status(self.gestart("20.00")), "paid")

    # --- wachten ------------------------------------------------------------------------
    def test_de_kassa_wacht_tot_de_terminal_klaar_is(self) -> None:
        """Dossiercases R1A en R1B: geen eigen korte timer."""
        payment = self.gestart("9.00")
        for _ in range(4):
            self.assertEqual(self.status(payment), "waiting")
            self.ccv.advance(timedelta(seconds=2))
        self.ccv.advance(timedelta(seconds=2))

        self.assertEqual(self.status(payment), "paid")

    def test_de_statuscheck_vindt_het_geld_zonder_melding_van_ccv(self) -> None:
        for bedrag, checks in (("12.00", 1), ("13.00", 2), ("14.00", 3)):
            with self.subTest(bedrag=bedrag):
                payment = self.gestart(bedrag)

                staten = [self.status(payment) for _ in range(checks)]

                self.assertEqual(staten, ["waiting"] * (checks - 1) + ["paid"])

    def test_tweede_pin_start_niet_zolang_de_eerste_op_de_terminal_staat(self) -> None:
        self.gestart("9.00")

        resp = self.start("20.00")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self.aanroepen("/payment"), 1)

    # --- niet bevestigd -----------------------------------------------------------------
    def test_onbekende_uitkomst_wordt_niet_bevestigd_en_nooit_betaald(self) -> None:
        for bedrag, wacht in (("8.00", timedelta(0)), ("11.00", _TIEN_SECONDEN)):
            with self.subTest(bedrag=bedrag):
                payment = self.gestart(bedrag)
                self.ccv.advance(wacht)

                self.status(payment)
                self.status(payment)

                self.assertEqual(payment.status, "pending")
                self.assertIsNotNone(payment.pos_needs_human_at)
                self.assertIsNotNone(payment.pos_set_aside_at)
                self.assertNotEqual(self.bestelling(payment).status, "completed")
        # De terminal en de kassa zijn vrij voor een volgende klant.
        self.assertEqual(self.status(self.gestart("20.00")), "paid")

    # --- afbreken -----------------------------------------------------------------------
    def test_afbreken_dat_niet_aankomt_zet_opzij_en_de_uitkomst_landt_alsnog(self) -> None:
        """Dossiercase F1B: de terminal reageert niet op afbreken."""
        for bedrag, eindstatus in (("15.00", "paid"), ("16.00", "failed")):
            with self.subTest(bedrag=bedrag):
                payment = self.gestart(bedrag)

                self.assertEqual(self.annuleer(payment).status_code, 200)

                self.assertEqual(payment.status, "pending")
                self.assertIsNotNone(payment.pos_set_aside_at)
                self.ccv.advance(_TIEN_SECONDEN)
                self.status(payment)
                self.assertEqual(payment.status, eindstatus)

    def test_afbreken_dat_aankomt_boekt_niets(self) -> None:
        """Dossiercase F1A."""
        payment = self.gestart("17.00")

        self.assertEqual(self.annuleer(payment).status_code, 200)
        self.ccv.advance(_TIEN_SECONDEN)
        self.status(payment)

        self.assertEqual(payment.status, "cancelled")
        self.assertIsNone(payment.paid_at)
        self.assertEqual(self.bestelling(payment).status, "cancelled")

    def test_herhaald_afbreken_geeft_een_enkele_intrekpoging(self) -> None:
        """Dossiercase F1D: hameren op afbreken maakt niets stuk en vraagt CCV één keer."""
        payment = self.gestart("17.00")

        codes = [self.annuleer(payment).status_code for _ in range(4)]

        self.assertEqual(codes[0], 200)
        self.assertNotIn(502, codes)
        self.assertEqual(self.aanroepen("/cancel"), 1)
        self.ccv.advance(_TIEN_SECONDEN)
        self.status(payment)
        self.assertEqual(payment.status, "cancelled")

    def test_afbreken_van_een_betaalde_pin_wordt_geweigerd(self) -> None:
        payment = self.gestart("13.00")
        self.status(payment)  # CCV weet nu dat er betaald is; lokaal nog pending

        resp = self.annuleer(payment)

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(self.aanroepen("/cancel"), 0)
        self.assertNotEqual(self.bestelling(payment).status, "cancelled")

    # --- onzeker en fail-closed -----------------------------------------------------------
    def test_antwoord_op_starten_kwijt_dezelfde_sleutel_herneemt_dezelfde_transactie(self) -> None:
        """Regels 3 en 4: onzeker is niet afgewezen, en dezelfde sleutel is dezelfde poging."""
        self.hang_in(AntwoordKwijt(self.ccv))
        sleutel = str(uuid4())

        with self.assertLogs("payments", "WARNING"):
            eerste = self.start("20.00", sleutel)
        self.assertEqual(eerste.status_code, 400, eerste.content)
        payment = Payment.objects.get(method="pointofsale")
        self.assertEqual(
            (payment.status, payment.provider_creation_status, payment.pos_reference),
            ("pending", "ambiguous", ""),
        )

        tweede = self.start("20.00", sleutel)

        self.assertEqual(tweede.status_code, 200, tweede.content)
        payment.refresh_from_db()
        self.assertEqual(payment.pos_reference, self.ccv.reference_for(sleutel))
        self.assertEqual(Payment.objects.filter(method="pointofsale").count(), 1)
        self.assertEqual(self.status(payment), "paid")

    def test_zonder_ccv_sleutel_geen_aanroep_en_geen_betaling(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="")

        with self.assertLogs("kassa", "ERROR"):
            resp = self.start("20.00")

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(self.ccv.requests, [])
        self.assertFalse(Payment.objects.filter(method="pointofsale").exists())

    def test_ccv_onbereikbaar_bij_de_statuscheck_laat_de_pin_leven(self) -> None:
        """Dossiercase Q1G: geen antwoord is geen uitspraak."""
        payment = self.gestart("20.00")
        with (
            patch(_TRANSPORT, side_effect=CcvTransportError("ConnectTimeout")),
            self.assertLogs(level="WARNING"),
        ):
            self.assertEqual(self.status(payment), "waiting")
        self.assertEqual(payment.status, "pending")

        self.assertEqual(self.status(payment), "paid")
