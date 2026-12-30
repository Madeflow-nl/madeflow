"""De Pin Vandaag-stekker haalt het contract van de stekkerdoos (ADR-0020, PV_5a).

De achterkant is een klein nep-transport voor de contracttest, en de nagebootste Pin
Vandaag voor de rest. Sleutel, terminal en referenties zijn verzonnen.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from unittest.mock import patch

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from payments.models import Payment, TenantPaymentSettings
from payments.pin_attempt import Verdict
from payments.pinvandaag_wire import PvResponse, PvTransportError
from payments.terminal_provider_pinvandaag import (
    CALLBACK_PATH,
    PinVandaagTerminalProvider,
    callback_url_for,
    pinvandaag_verdict,
)
from payments.tests_terminal_provider_contract import TerminalProviderContract

_SLEUTEL = "pv-nepsleutel-voor-de-stekkertest"  # noqa: S105
_TRANSPORT = "payments.pinvandaag_client.requests_transport"
_WEBHOOK = "https://kassa.voorbeeld.test/api/payments/webhook/"


class NepAchterkant:
    """Antwoordt wat de contracttest klaarzet; telt elke aanroep."""

    def __init__(self) -> None:
        self.aanroepen: list[tuple[str, dict[str, Any]]] = []
        self.status = "pending"
        self.intrekbaar = False
        self.start: PvResponse | Exception = PvResponse(
            200, {"transactionId": "PV-START", "status": "started"}
        )

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        timeout: float,
    ) -> PvResponse:
        pad = url.rsplit("/instore/transactions", 1)[-1]
        self.aanroepen.append((pad, dict(json_body or {})))
        if pad == "/start":
            if isinstance(self.start, Exception):
                raise self.start
            return self.start
        if pad == "/stop":
            if not self.intrekbaar:
                return PvResponse(400, {"errorMsg": "Cannot cancel"})
            self.status = "failed"
            return PvResponse(200, {"transactionId": "kenmerk_1", "status": "failed"})
        return PvResponse(200, {"transactionId": "kenmerk_1", "status": self.status})


@override_settings(PINVANDAAG_LIVE_ALLOWED=True)
class PinVandaagTerminalProviderContractTests(TerminalProviderContract, MadeFlowTestCase):
    """Pin Vandaag haalt het contract."""

    provider_key = "pinvandaag"
    statussen = {
        "started": Verdict.OPEN,
        "pending": Verdict.OPEN,
        "success": Verdict.PAID,
        "failed": Verdict.FAILED,
    }

    def setUp(self) -> None:
        self.achterkant = NepAchterkant()
        patcher = patch(_TRANSPORT, self.achterkant)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        # Pin Vandaag vraagt bij elke aanroep de terminal; de reservering legt hem vast.
        self.payment.metadata = {"terminal_id": self.terminal.mollie_terminal_id}
        self.payment.save(update_fields=["metadata"])

    def maak_stekker(self) -> PinVandaagTerminalProvider:
        return PinVandaagTerminalProvider()

    def geef_sleutel(self, tenant: Any) -> None:
        TenantPaymentSettings.objects.update_or_create(
            tenant=tenant, defaults={"pinvandaag_api_key": _SLEUTEL}
        )

    def haal_sleutel_weg(self, tenant: Any) -> None:
        TenantPaymentSettings.objects.filter(tenant=tenant).update(pinvandaag_api_key="")

    def zet_kenmerk(self, payment: Payment, kenmerk: str) -> None:
        payment.pos_provider = "pinvandaag"
        payment.pos_reference = kenmerk
        payment.save(update_fields=["pos_provider", "pos_reference"])

    def achterkant_antwoordt_status(self, status: str, *, annuleerbaar: bool = False) -> None:
        self.achterkant.status = status
        self.achterkant.intrekbaar = annuleerbaar

    def achterkant_neemt_opdracht_aan(self, kenmerk: str) -> None:
        self.achterkant.start = PvResponse(200, {"transactionId": kenmerk, "status": "started"})

    def achterkant_weigert_opdracht(self, *, definitief: bool) -> None:
        self.achterkant.start = (
            PvResponse(400, {"errorMsg": "ongeldig"})
            if definitief
            else PvTransportError("ReadTimeout")
        )

    def achterkant_weigert_intrekken(self) -> None:
        self.achterkant.intrekbaar = False

    def aantal_aanroepen(self) -> int:
        return len(self.achterkant.aanroepen)


class UitspraakTests(MadeFlowTestCase):
    def test_vertaling(self) -> None:
        self.assertEqual(pinvandaag_verdict("success"), Verdict.PAID)
        self.assertEqual(pinvandaag_verdict("failed"), Verdict.FAILED)
        for status in ("started", "pending", "", "processing"):
            with self.subTest(status=status):
                self.assertEqual(pinvandaag_verdict(status), Verdict.OPEN)

    def test_callback_adres_alleen_op_https(self) -> None:
        self.assertEqual(
            callback_url_for(_WEBHOOK, "abc"),
            f"https://kassa.voorbeeld.test{CALLBACK_PATH}abc/",
        )
        self.assertEqual(callback_url_for("http://localhost:8000/x/", "abc"), "")

    def test_stekker_eigenschappen(self) -> None:
        stekker = PinVandaagTerminalProvider()
        self.assertEqual(stekker.order_payment_method, "ccv")
        self.assertIs(stekker.orphan_may_close_locally, False)
