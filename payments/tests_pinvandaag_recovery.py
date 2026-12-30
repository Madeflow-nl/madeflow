"""Onzekere Pin Vandaag-start: eerst de laatste transactie opvragen, niet blokkeren (PV_5b).

Door ``create_pos_payment`` heen, tegen de nagebootste Pin Vandaag. Elke rij uit de tabel
in ``docs/features/pinvandaag-pinterminal.md`` heeft hier een test. Alles verzonnen.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from django.test import override_settings

from payments.models import Payment, TenantPaymentSettings
from payments.pinvandaag_fake import (
    START_TIMEOUT_AANGEKOMEN,
    START_TIMEOUT_NIET_AANGEKOMEN,
    FakePinVandaag,
)
from payments.pinvandaag_wire import PvResponse, PvTransportError
from payments.services_terminal import PosPaymentError
from payments.tests_pos_payment_idempotency import PosIdempotencyFixture

_SLEUTEL = "pv-nepsleutel-voor-het-herstel"  # noqa: S105
_TRANSPORT = "payments.pinvandaag_client.requests_transport"


class _MetStoring(FakePinVandaag):
    """Laat ``last_transaction`` stranden, voor de rij "aanroep faalt zelf"."""

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        timeout: float,
    ) -> PvResponse:
        if url.endswith("/last_transaction"):
            raise PvTransportError("ConnectionError")
        return super().__call__(method, url, headers=headers, json_body=json_body, timeout=timeout)


class PinVandaagHerstelBasis(PosIdempotencyFixture):
    """Opzet zonder tests: Pin Vandaag-terminal, sleutel en de nagebootste Pin Vandaag."""

    def setUp(self) -> None:
        super().setUp()
        self.terminal.provider = "pinvandaag"
        self.terminal.save(update_fields=["provider"])
        TenantPaymentSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"pinvandaag_api_key": _SLEUTEL}
        )
        self.fake = FakePinVandaag(api_key=_SLEUTEL, terminals={"term_idempotent"})
        self.fake.next_pending_reads = 99  # betalingen blijven lopen tot de test ze afrondt
        self.patcher = patch(_TRANSPORT, self.fake)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def onzeker(self, scenario: str, *, order: Any = None) -> tuple[Payment, UUID]:
        key = uuid4()
        self.fake.next_start = scenario
        with self.assertRaises(PosPaymentError):
            self._call(key, order=order)
        intent = Payment.objects.get(idempotency_key=str(key))
        self.assertEqual(intent.provider_creation_status, "ambiguous")
        return intent, key

    def starts(self) -> int:
        return sum(1 for pad, _ in self.fake.calls if pad.endswith("/start"))


@override_settings(PINVANDAAG_LIVE_ALLOWED=True)
class PinVandaagHerstelTests(PinVandaagHerstelBasis):

    # --- staat op de terminal ----------------------------------------------------------

    def test_eigen_lopende_betaling_wordt_geadopteerd_zonder_tweede_start(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_AANGEKOMEN)

        payment = self._call(key)

        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.assertEqual(payment.pos_provider, "pinvandaag")
        self.assertEqual(payment.pos_reference, self.fake.transactions[0].transaction_id)
        self.assertEqual(self.starts(), 1)
        self.assertEqual(len(self.fake.transactions), 1)

    def test_ook_met_een_nieuwe_sleutel_geen_tweede_start(self) -> None:
        intent, _ = self.onzeker(START_TIMEOUT_AANGEKOMEN)

        payment = self._call(uuid4())

        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(self.starts(), 1)

    def test_eigen_geslaagde_betaling_wordt_betaald_en_start_niet_opnieuw(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_AANGEKOMEN)
        self.fake.finish(self.fake.transactions[0].transaction_id, "success")

        payment = self._call(key)

        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(payment.status, "paid")
        self.assertEqual(self.starts(), 1)

    def test_eigen_mislukte_betaling_wordt_mislukt_en_een_nieuwe_start_gaat_door(self) -> None:
        intent, _ = self.onzeker(START_TIMEOUT_AANGEKOMEN)
        self.fake.finish(self.fake.transactions[0].transaction_id, "failed")

        payment = self._call(uuid4())

        intent.refresh_from_db()
        self.assertEqual(intent.status, "failed")
        self.assertNotEqual(payment.pk, intent.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.assertEqual(self.starts(), 2)

    # --- staat er niet op --------------------------------------------------------------

    def test_niet_aangekomen_start_wordt_veilig_herstart_met_dezelfde_sleutel(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_NIET_AANGEKOMEN)

        payment = self._call(key)

        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.assertEqual([t.own_reference for t in self.fake.transactions], [str(key)])

    def test_niet_aangekomen_na_een_oudere_betaling_herstart_ook(self) -> None:
        self.fake.local_pin("term_idempotent")
        intent, key = self.onzeker(START_TIMEOUT_NIET_AANGEKOMEN)

        payment = self._call(key)

        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(self.fake.transactions[-1].own_reference, str(key))

    def test_herstart_op_een_bezette_terminal_blijft_onzeker_en_zegt_bezet(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_NIET_AANGEKOMEN)
        self.fake.local_pin("term_idempotent", status="started")

        with self.assertRaises(PosPaymentError):
            self._call(key)

        intent.refresh_from_db()
        self.assertEqual(intent.status, "pending")
        self.assertEqual(intent.provider_creation_status, "ambiguous")

    # --- de vraag zelf faalt -----------------------------------------------------------

    def test_als_de_terminal_niet_te_controleren_is_start_er_niets(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_AANGEKOMEN)
        storing = _MetStoring(api_key=_SLEUTEL, terminals={"term_idempotent"})
        storing.transactions = self.fake.transactions
        self.patcher.stop()
        with patch(_TRANSPORT, storing):
            with self.assertRaises(PosPaymentError):
                self._call(key)
        self.patcher.start()

        self.assertFalse(any(p.endswith("/start") for p, _ in storing.calls))
        intent.refresh_from_db()
        self.assertEqual(intent.provider_creation_status, "ambiguous")
        self.assertIsNone(intent.pos_set_aside_at)
