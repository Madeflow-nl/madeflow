"""De Pin Vandaag-stekker tegen de nagebootste Pin Vandaag (PV_5a-bis).

Starten, callback-geheim, bezet, bonnen, afbreken en het slot. Alles verzonnen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment, PinReceipt, TenantPaymentSettings
from payments.pin_attempt import Verdict
from payments.pinvandaag_fake import FakePinVandaag
from payments.terminal_provider_pinvandaag import (
    CALLBACK_PATH,
    PinVandaagTerminalProvider,
    callback_secret_hash,
)
from payments.terminal_providers import TerminalSubmitError, provider_for_terminal

_SLEUTEL = "pv-nepsleutel-voor-de-stekkertest"  # noqa: S105
_TRANSPORT = "payments.pinvandaag_client.requests_transport"
_WEBHOOK = "https://kassa.voorbeeld.test/api/payments/webhook/"


@override_settings(PINVANDAAG_LIVE_ALLOWED=True)
class StekkerMetNabootsingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake = FakePinVandaag(api_key=_SLEUTEL, terminals={"PV-TERM-1"})
        patcher = patch(_TRANSPORT, self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        TenantPaymentSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"pinvandaag_api_key": _SLEUTEL}
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="PV-TERM-1",
            provider="pinvandaag",
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-12-05",
            order_number="PV-1",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("6.50"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("6.50"),
            status="pending",
            method="pointofsale",
            provider_creation_status="reserved",
            intent_tenant_id=self.tenant.pk,
            idempotency_key="0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",
            metadata={"terminal_id": "PV-TERM-1"},
        )
        self.stekker = provider_for_terminal(self.terminal)

    def submit(self, webhook_url: str = _WEBHOOK) -> Any:
        return self.stekker.submit(
            self.stekker.open_session(self.tenant),
            order=self.order,
            terminal=self.terminal,
            payment=self.payment,
            charge=Decimal("6.50"),
            webhook_url=webhook_url,
            key=str(self.payment.idempotency_key),
        )

    def kenmerk(self, transaction_id: str) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(
            pos_provider="pinvandaag", pos_reference=transaction_id
        )
        self.payment.refresh_from_db()

    def test_terminal_met_pinvandaag_krijgt_de_pinvandaag_stekker(self) -> None:
        self.assertIsInstance(self.stekker, PinVandaagTerminalProvider)

    def test_submit_stuurt_sleutel_als_eigen_referentie_en_bedrag_in_centen(self) -> None:
        submission = self.submit()

        transactie = self.fake.get(submission.provider_id)
        self.assertEqual(transactie.own_reference, self.payment.idempotency_key)
        self.assertEqual(transactie.amount, 650)
        self.assertEqual(submission.verdict, Verdict.OPEN)

    def test_callback_geheim_alleen_als_hash_op_de_betaling(self) -> None:
        submission = self.submit()

        callback = self.fake.get(submission.provider_id).callback_url
        self.assertTrue(callback.startswith(f"https://kassa.voorbeeld.test{CALLBACK_PATH}"))
        geheim = callback.removeprefix(f"https://kassa.voorbeeld.test{CALLBACK_PATH}").strip("/")
        self.assertGreaterEqual(len(geheim), 32)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.pos_callback_secret_hash, callback_secret_hash(geheim))
        self.assertNotIn(geheim, str(self.payment.metadata))

    def test_elke_start_een_nieuw_geheim(self) -> None:
        self.fake.next_pending_reads = 0
        eerste = self.fake.get(self.submit().provider_id)
        self.fake.finish(eerste.transaction_id)
        tweede = self.fake.get(self.submit().provider_id)
        self.assertNotEqual(eerste.callback_url, tweede.callback_url)

    def test_zonder_https_geen_callback(self) -> None:
        submission = self.submit("http://localhost:8000/api/payments/webhook/")
        self.assertEqual(self.fake.get(submission.provider_id).callback_url, "")

    def test_bezette_terminal_is_definitief_en_bezet(self) -> None:
        self.fake.next_pending_reads = 99
        self.submit()

        with self.assertRaises(TerminalSubmitError) as ctx:
            self.submit()

        self.assertTrue(ctx.exception.definitive)
        self.assertTrue(ctx.exception.busy)

    def test_lezen_bewaart_de_bonnen_bij_een_einduitspraak(self) -> None:
        self.kenmerk(self.submit().provider_id)

        reading = self.stekker.read(self.tenant, self.payment)

        self.assertEqual(reading.verdict, Verdict.PAID)
        bon = PinReceipt.objects.get(payment_id=self.payment.pk)
        self.assertIn("KLANTBON", bon.customer_receipt)
        self.assertIn("JOURNAAL", bon.journal_receipt)

    def test_lezen_zonder_terminal_is_een_fout_geen_aanname(self) -> None:
        self.kenmerk("PV-1")
        Payment.objects.filter(pk=self.payment.pk).update(metadata={})
        self.payment.refresh_from_db()
        with self.assertRaises(ValueError):
            self.stekker.read(self.tenant, self.payment)

    def test_afbreken_is_alleen_waar_als_de_terminal_failed_meldt(self) -> None:
        self.fake.ccv_terminal = False
        self.fake.next_pending_reads = 99
        self.kenmerk(self.submit().provider_id)
        reading = self.stekker.read(self.tenant, self.payment)

        self.assertIs(self.stekker.cancel(self.tenant, self.payment, reading), True)

    def test_afbreken_dat_de_terminal_negeert_is_niet_waar(self) -> None:
        self.fake.ccv_terminal = False
        self.fake.stop_effective = False
        self.fake.next_pending_reads = 99
        self.kenmerk(self.submit().provider_id)
        reading = self.stekker.read(self.tenant, self.payment)

        self.assertIs(self.stekker.cancel(self.tenant, self.payment, reading), False)

    def test_na_drie_keer_afbreken_niet_nog_eens(self) -> None:
        self.fake.stop_effective = False
        self.fake.next_pending_reads = 99
        self.kenmerk(self.submit().provider_id)
        self.fake.transactions[-1].cancel_counter = 3
        stops_voor = sum(1 for pad, _ in self.fake.calls if pad.endswith("/stop"))
        reading = self.stekker.read(self.tenant, self.payment)

        self.assertIs(self.stekker.cancel(self.tenant, self.payment, reading), False)
        stops_na = sum(1 for pad, _ in self.fake.calls if pad.endswith("/stop"))
        self.assertEqual(stops_voor, stops_na)

    def test_betaling_van_een_andere_bakkerij_is_niet_te_lezen_met_deze_sleutel(self) -> None:
        """De sleutel komt altijd van de bakkerij zelf; zonder eigen sleutel geen aanroep."""
        self.kenmerk(self.submit().provider_id)
        aanroepen = len(self.fake.calls)
        with self.assertRaises(ImproperlyConfigured):
            self.stekker.read(self.other_tenant, self.payment)
        self.assertEqual(len(self.fake.calls), aanroepen)

    @override_settings(PINVANDAAG_LIVE_ALLOWED=False)
    def test_slot_dicht_geeft_geen_sessie(self) -> None:
        with self.assertRaises(ImproperlyConfigured):
            self.stekker.open_session(self.tenant)
        self.assertEqual(self.fake.calls, [])
