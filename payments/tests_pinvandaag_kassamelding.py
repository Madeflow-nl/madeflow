"""Wat de kassier ziet na een onzekere Pin Vandaag-start (PV_5c).

Pin Vandaag kent geen idempotentie; de kassier kan zien of het bedrag op de terminal staat.
Voor Mollie en CCV verandert de melding niet. Alles verzonnen.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import override_settings
from mollie.api.error import RequestError

from payments.pinvandaag_fake import START_TIMEOUT_AANGEKOMEN, START_TIMEOUT_NIET_AANGEKOMEN
from payments.services_terminal import (
    _POS_LOOK_AT_TERMINAL,
    _POS_START_FAILED,
    _POS_TERMINAL_BUSY,
    _POS_TERMINAL_CHECK_FAILED,
    PosPaymentError,
)
from payments.tests_pinvandaag_recovery import _TRANSPORT, PinVandaagHerstelBasis, _MetStoring
from payments.tests_pos_payment_idempotency import _CLIENT, PosIdempotencyFixture


@override_settings(PINVANDAAG_LIVE_ALLOWED=True)
class PinVandaagKassameldingTests(PinVandaagHerstelBasis):
    def melding(self, key: object, **kwargs: object) -> str:
        with self.assertRaises(PosPaymentError) as ctx:
            self._call(key, **kwargs)  # type: ignore[arg-type]
        return str(ctx.exception)

    def test_onzekere_start_zegt_kijk_op_de_pinautomaat(self) -> None:
        self.fake.next_start = START_TIMEOUT_AANGEKOMEN
        self.assertEqual(self.melding(uuid4()), _POS_LOOK_AT_TERMINAL)
        self.assertIn("Kijk op de pinautomaat", _POS_LOOK_AT_TERMINAL)
        self.assertIn("Opnieuw", _POS_LOOK_AT_TERMINAL)

    def test_herstart_op_een_bezette_terminal_zegt_bezet(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_NIET_AANGEKOMEN)
        self.fake.local_pin("term_idempotent", status="started")
        self.assertEqual(self.melding(key), _POS_TERMINAL_BUSY)

    def test_terminal_niet_te_controleren_zegt_dat(self) -> None:
        _intent, key = self.onzeker(START_TIMEOUT_AANGEKOMEN)
        storing = _MetStoring(api_key=self.fake.api_key, terminals={"term_idempotent"})
        self.patcher.stop()
        with patch(_TRANSPORT, storing):
            self.assertEqual(self.melding(key), _POS_TERMINAL_CHECK_FAILED)
        self.patcher.start()


class MollieMeldingOngewijzigdTests(PosIdempotencyFixture):
    def test_onzekere_mollie_start_houdt_de_oude_melding(self) -> None:
        client = MagicMock()
        client.payments.create.side_effect = RequestError("response kwijt")
        with patch(_CLIENT, return_value=client), self.assertRaises(PosPaymentError) as ctx:
            self._call(uuid4())
        self.assertEqual(str(ctx.exception), _POS_START_FAILED)
