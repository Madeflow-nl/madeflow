"""Tap to Pay via de CCV SoftPOS-app: de stekkerkant (PLAN_KASSA_HANDHELD COMMIT_17).

Tegen de nagebootste CCV (``payments/ccv_fake.py``); er is nog geen CCV-testsleutel. Sleutel,
terminal en bedragen zijn verzonnen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.ccv_client import CcvClient
from payments.ccv_fake import FakeCcv
from payments.ccv_wire import CcvError, CcvResponse
from payments.models import MollieTerminal, Payment, TenantPaymentSettings
from payments.pin_attempt import Verdict
from payments.services_ccv_softpos import (
    deeplink,
    is_softpos_terminal,
    link_for,
    return_url_for,
    softpos_allowed,
)
from payments.terminal_provider_ccv import CcvTerminalProvider
from payments.terminal_providers import TerminalSubmitError

_SLEUTEL = "t_nepsleutel-voor-softpos"  # noqa: S105
_TRANSPORT = "payments.ccv_client.requests_transport"
_WEBHOOK = "https://kassa.softpos.test/api/payments/webhook/"


class DeeplinkTests(SimpleTestCase):
    def test_slot_staat_standaard_dicht(self) -> None:
        self.assertFalse(softpos_allowed())

    def test_deeplink_naar_de_app_met_terugkeer_op_de_kassa(self) -> None:
        terug = return_url_for(_WEBHOOK, 42)
        link = deeplink("MTX-1", terug)

        delen = urlsplit(link)
        self.assertEqual((delen.scheme, delen.netloc), ("ccvsoftpos", "transaction"))
        vraag = parse_qs(delen.query)
        self.assertEqual(vraag["methodTransactionId"], ["MTX-1"])
        self.assertEqual(vraag["callback"], ["https://kassa.softpos.test/softpos/terug/?order=42"])

    @override_settings(CCV_SOFTPOS_SCHEME="ccvsoftpos-demo")
    def test_demo_app_via_instelling(self) -> None:
        self.assertTrue(deeplink("MTX-1", "https://x.test/").startswith("ccvsoftpos-demo://"))

    def test_client_eist_een_softpos_kenmerk(self) -> None:
        """Aangenomen zonder methodTransactionId: onzeker, de app is niet te openen."""

        def zonder(method: str, url: str, **_: Any) -> CcvResponse:
            return CcvResponse(200, {"reference": "REF-1", "status": "pending"})

        client = CcvClient(_SLEUTEL, transport=zonder)
        with self.assertRaises(CcvError) as ctx:
            client.start_softpos_payment(
                amount=Decimal("3.50"), idempotency_reference="k-1", terminal_id="SP-1"
            )
        self.assertFalse(ctx.exception.definitive)


class SoftposStekkerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=_SLEUTEL)
        self.ccv = FakeCcv(_SLEUTEL)
        patcher = patch(_TRANSPORT, self.ccv)
        patcher.start()
        self.addCleanup(patcher.stop)
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Terras")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=locatie,
            mollie_terminal_id="SP-0001",
            provider="ccv",
            softpos=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=locatie,
            pickup_date="2026-12-15",
            order_number="SOFT-1",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("7.50"),
            status="pending",
            method="pointofsale",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key="softpos-key",
        )
        self.stekker = CcvTerminalProvider()

    def _submit(self, bedrag: str = "7.50") -> Any:
        return self.stekker.submit(
            self.stekker.open_session(self.tenant),
            order=self.order,
            terminal=self.terminal,
            payment=self.payment,
            charge=Decimal(bedrag),
            webhook_url=_WEBHOOK,
            key="softpos-key",
        )

    def test_slot_dicht_niets_naar_ccv(self) -> None:
        with self.assertRaises(TerminalSubmitError) as ctx:
            self._submit()

        self.assertTrue(ctx.exception.definitive)
        self.assertEqual(self.ccv.requests, [])
        self.assertFalse(is_softpos_terminal(self.terminal))
        self.assertEqual(link_for(self.payment), "")

    @override_settings(CCV_SOFTPOS_ALLOWED=True)
    def test_start_met_softpos_en_deeplink_bewaard(self) -> None:
        submission = self._submit()

        self.assertEqual(submission.verdict, Verdict.OPEN)
        self.assertTrue(is_softpos_terminal(self.terminal))
        link = link_for(self.payment)
        self.assertTrue(link.startswith("ccvsoftpos://transaction?"))
        self.assertIn("methodTransactionId=NEPMTX-" + submission.provider_id, link)

    @override_settings(CCV_SOFTPOS_ALLOWED=True)
    def test_uitkomst_komt_uit_het_lezen_bij_ccv(self) -> None:
        """De app-terugkeer is geen bewijs; ``read`` bij CCV beslist (geslaagd en mislukt)."""
        for bedrag, verwacht in (("7.50", Verdict.PAID), ("5.00", Verdict.FAILED)):
            with self.subTest(bedrag=bedrag):
                cache.clear()
                self.payment.idempotency_key = f"softpos-{bedrag}"
                submission = self.stekker.submit(
                    self.stekker.open_session(self.tenant),
                    order=self.order,
                    terminal=self.terminal,
                    payment=self.payment,
                    charge=Decimal(bedrag),
                    webhook_url=_WEBHOOK,
                    key=f"softpos-{bedrag}",
                )
                self.payment.pos_provider = "ccv"
                self.payment.pos_reference = submission.provider_id
                self.assertEqual(self.stekker.read(self.tenant, self.payment).verdict, verwacht)

    @override_settings(CCV_SOFTPOS_ALLOWED=True)
    def test_vaste_terminal_blijft_terminal(self) -> None:
        self.terminal.softpos = False
        self.terminal.save(update_fields=["softpos"])

        self._submit()

        self.assertEqual(link_for(self.payment), "")
        self.assertFalse(is_softpos_terminal(self.terminal))
