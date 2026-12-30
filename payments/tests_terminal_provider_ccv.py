"""De CCV-stekker haalt het contract van de stekkerdoos (ADR-0020, CCV_4a).

De achterkant is een klein nep-transport voor de contracttest, en de nagebootste CCV voor
de simulatorbedragen. Sleutel, terminal en referenties zijn verzonnen.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from payments.ccv_fake import FakeCcv
from payments.ccv_wire import CcvError, CcvResponse, CcvTransportError
from payments.models import Payment, TenantPaymentSettings
from payments.pin_attempt import Verdict
from payments.terminal_provider_ccv import CcvTerminalProvider, ccv_verdict
from payments.terminal_providers import TerminalSubmitError
from payments.tests_terminal_provider_contract import TerminalProviderContract

_SLEUTEL = "t_nepsleutel-voor-de-stekkertest"  # noqa: S105
_TRANSPORT = "payments.ccv_client.requests_transport"


class NepAchterkant:
    """Antwoordt wat de contracttest klaarzet; telt elke aanroep."""

    def __init__(self) -> None:
        self.aanroepen: list[tuple[str, str]] = []
        self.status = "pending"
        self.intrekbaar = False
        self.intrekken_heeft_effect = True
        self.start: CcvResponse | Exception = CcvResponse(
            200, {"reference": "REF-START", "status": "pending"}
        )

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        params: Mapping[str, str] | None,
        timeout: float,
    ) -> CcvResponse:
        pad = url.split("/api/v1", 1)[-1]
        self.aanroepen.append((method, pad))
        if pad == "/payment":
            if isinstance(self.start, Exception):
                raise self.start
            return self.start
        if pad == "/cancel":
            if not self.intrekbaar:
                return CcvResponse(400, {"type": "process_error"})
            if self.intrekken_heeft_effect:
                self.status = "failed:cancelled"
            return CcvResponse(200, None)
        status, _, faalcode = self.status.partition(":")
        body = {"reference": pad.rsplit("/", 1)[-1], "status": status}
        if faalcode:
            body["failureCode"] = faalcode
        return CcvResponse(200, body)


class CcvTerminalProviderContractTests(TerminalProviderContract, MadeFlowTestCase):
    """CCV haalt het contract."""

    provider_key = "ccv"
    # Een faalcode staat achter een dubbele punt; de nep-achterkant splitst hem weer.
    statussen = {
        "pending": Verdict.OPEN,
        "success": Verdict.PAID,
        "failed": Verdict.FAILED,
        "failed:processing_error": Verdict.FAILED,
        "failed:cancelled": Verdict.CANCELLED,
        "failed:expired": Verdict.EXPIRED,
        "manualintervention": Verdict.NEEDS_HUMAN,
    }

    def setUp(self) -> None:
        self.achterkant = NepAchterkant()
        patcher = patch(_TRANSPORT, self.achterkant)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def maak_stekker(self) -> CcvTerminalProvider:
        return CcvTerminalProvider()

    def geef_sleutel(self, tenant: Any) -> None:
        TenantPaymentSettings.objects.filter(tenant=tenant).update(ccv_api_key=_SLEUTEL)

    def haal_sleutel_weg(self, tenant: Any) -> None:
        TenantPaymentSettings.objects.filter(tenant=tenant).update(ccv_api_key="")

    def zet_kenmerk(self, payment: Payment, kenmerk: str) -> None:
        payment.pos_provider = "ccv"
        payment.pos_reference = kenmerk
        payment.save(update_fields=["pos_provider", "pos_reference"])

    def achterkant_antwoordt_status(self, status: str, *, annuleerbaar: bool = False) -> None:
        self.achterkant.status = status
        self.achterkant.intrekbaar = annuleerbaar

    def achterkant_neemt_opdracht_aan(self, kenmerk: str) -> None:
        self.achterkant.start = CcvResponse(200, {"reference": kenmerk, "status": "pending"})

    def achterkant_weigert_opdracht(self, *, definitief: bool) -> None:
        self.achterkant.start = (
            CcvResponse(400, {"type": "input_error", "message": "ongeldig"})
            if definitief
            else CcvTransportError("ReadTimeout")
        )

    def achterkant_weigert_intrekken(self) -> None:
        self.achterkant.intrekbaar = False

    def aantal_aanroepen(self) -> int:
        return len(self.achterkant.aanroepen)

    # --- eigen aan CCV ------------------------------------------------------------------
    def test_venster_kenmerk_en_betaalwijze(self) -> None:
        self.assertEqual(self.stekker.idempotency_window, timedelta(hours=24))
        self.assertEqual(self.stekker.reference_field, "pos_reference")
        self.assertEqual(self.stekker.order_payment_method, "ccv")

    def test_ccv_kan_niet_zeggen_of_de_terminal_bezet_is(self) -> None:
        sessie = self.stekker.open_session(self.tenant)

        bezet = self.stekker.terminal_occupied(
            sessie, tenant=self.tenant, terminal=self.terminal, exclude_order=self.order
        )

        self.assertIs(bezet, False)
        self.assertEqual(self.aantal_aanroepen(), 0)

    def test_bezette_terminal_is_definitief_en_draagt_bezet(self) -> None:
        self.achterkant.start = CcvResponse(500, {"message": "TERMINAL_ALREADY_IN_USE"})

        with self.assertLogs("payments", "WARNING"), self.assertRaises(TerminalSubmitError) as ctx:
            self._submit()

        self.assertEqual((ctx.exception.definitive, ctx.exception.busy), (True, True))

    def test_serverfout_is_onzeker(self) -> None:
        self.achterkant.start = CcvResponse(504, {"type": "process_error"})

        with self.assertLogs("payments", "WARNING"), self.assertRaises(TerminalSubmitError) as ctx:
            self._submit()

        self.assertEqual((ctx.exception.definitive, ctx.exception.busy), (False, False))

    def test_toegestane_intrekking_zonder_gelezen_bewijs_telt_niet(self) -> None:
        """Regel 5: de terminal kan de betaling alsnog afmaken."""
        self.achterkant_antwoordt_status("pending", annuleerbaar=True)
        self.achterkant.intrekken_heeft_effect = False
        reading = self.stekker.read(self.tenant, self.payment)

        self.assertIs(self.stekker.cancel(self.tenant, self.payment, reading), False)
        self.assertIn(("POST", "/cancel"), self.achterkant.aanroepen)

    def test_verversen_laat_betaald_en_niet_bevestigd_landen(self) -> None:
        self.achterkant_antwoordt_status("manualintervention")
        self.stekker.refresh(self.tenant, self.payment)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        self.assertIsNotNone(self.payment.pos_needs_human_at)

        self.achterkant_antwoordt_status("success")
        self.stekker.refresh(self.tenant, self.payment)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")

    def test_leesfout_bij_verversen_verandert_niets(self) -> None:
        with (
            patch(_TRANSPORT, side_effect=CcvTransportError("Timeout")),
            self.assertLogs("payments", "WARNING"),
            self.assertRaises(CcvError),
        ):
            self.stekker.refresh(self.tenant, self.payment)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    def test_opdracht_draagt_bedrag_terminal_en_onze_sleutel(self) -> None:
        self.terminal.management_system_id = "MS-0001"
        self.terminal.save(update_fields=["management_system_id"])
        verstuurd: list[dict[str, Any]] = []

        def vang(method: str, url: str, **kwargs: Any) -> CcvResponse:
            verstuurd.append(kwargs)
            return CcvResponse(200, {"reference": "REF-1", "status": "pending"})

        with patch(_TRANSPORT, vang):
            self._submit()

        body = verstuurd[0]["json_body"]
        self.assertEqual(body["amount"], 12.5)
        self.assertEqual(body["details"]["terminalId"], "term_contract")
        self.assertEqual(body["details"]["managementSystemId"], "MS-0001")
        self.assertEqual(body["merchantOrderReference"], "CONTRACT-1")
        self.assertEqual(verstuurd[0]["headers"]["Idempotency-Reference"], "contract-key")


class CcvStekkerTegenDeSimulatorTests(MadeFlowTestCase):
    """De stekker tegen de nagebootste CCV: afbreken en de dossiercases over bedragen."""

    def setUp(self) -> None:
        super().setUp()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=_SLEUTEL)
        self.ccv = FakeCcv(_SLEUTEL, start=datetime(2026, 11, 23, 9, 0, tzinfo=UTC))
        patcher = patch(_TRANSPORT, self.ccv)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stekker = CcvTerminalProvider()
        self.sessie = self.stekker.open_session(self.tenant)

    def start(self, bedrag: str) -> Any:
        transactie = self.sessie.start_terminal_payment(
            amount=Decimal(bedrag), idempotency_reference=f"sleutel-{bedrag}", terminal_id="T-1"
        )
        return Payment(pos_provider="ccv", pos_reference=transactie.reference)

    def breek_af(self, payment: Any) -> bool:
        return self.stekker.cancel(self.tenant, payment, self.stekker.read(self.tenant, payment))

    def test_bedrag_15_en_16_intrekken_toegestaan_maar_niet_bewezen(self) -> None:
        for bedrag in ("15.00", "16.00"):
            with self.subTest(bedrag=bedrag):
                self.assertIs(self.breek_af(self.start(bedrag)), False)

    def test_bedrag_17_is_pas_ingetrokken_als_ccv_het_zegt(self) -> None:
        payment = self.start("17.00")

        self.assertIs(self.breek_af(payment), False)
        self.ccv.advance(timedelta(seconds=10))

        self.assertIs(self.stekker.read(self.tenant, payment).verdict, Verdict.CANCELLED)

    def test_gewone_betaling_weigert_intrekken_met_een_enkele_poging(self) -> None:
        payment = self.start("9.00")
        self.ccv.requests.clear()

        self.assertIs(self.breek_af(payment), False)

        self.assertEqual([pad for _, pad in self.ccv.requests].count("/cancel"), 1)

    def test_nul_en_negatief_bereiken_de_terminal_niet(self) -> None:
        """Dossiercases S1A en S1B."""
        for bedrag in ("0.00", "-5.00"):
            with self.subTest(bedrag=bedrag), self.assertRaises(CcvError):
                self.start(bedrag)
        self.assertEqual(self.ccv.requests, [])

    def test_vertaling_van_status_en_faalcode(self) -> None:
        self.assertIs(ccv_verdict("failed", "card_refused"), Verdict.FAILED)
        self.assertIs(ccv_verdict("success", "cancelled"), Verdict.PAID)
        self.assertIs(ccv_verdict("pending", "cancelled"), Verdict.OPEN)
