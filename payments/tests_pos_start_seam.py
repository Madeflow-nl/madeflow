"""De pinstart via de stekkerdoos: wat boven de naad beslist wordt (ADR-0020, NAAD_4).

Een neppe aanbieder bewijst dat ``create_pos_payment`` alleen via de stekker met de
buitenwereld praat, en dat definitief of onzeker door de stekker wordt beslist.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from payments.models import Payment
from payments.pin_attempt import PinAttemptState, Verdict, pin_attempt_state
from payments.services_terminal import PosPaymentError
from payments.terminal_providers import PROVIDERS, Submission, TerminalSubmitError
from payments.tests_pos_payment_idempotency import _CLIENT, PosIdempotencyFixture


class _NepAanbieder:
    """Stekker die niets naar buiten stuurt en opschrijft wat hem gevraagd wordt."""

    key = "nep"
    reference_field = "mollie_payment_id"
    idempotency_window = timedelta(hours=24)

    def __init__(self) -> None:
        self.gevraagd: list[str] = []
        self.antwoorden: list[Any] = []
        self.bezet = False
        self.zonder_sleutel = False

    def open_session(self, tenant: Any) -> str:
        self.gevraagd.append("open_session")
        if self.zonder_sleutel:
            raise ImproperlyConfigured("geen sleutel")
        return "sessie"

    def terminal_occupied(self, session: Any, **kwargs: Any) -> bool:
        self.gevraagd.append("terminal_occupied")
        return self.bezet

    def submit(self, session: Any, **kwargs: Any) -> Submission:
        self.gevraagd.append(f"submit:{kwargs['key']}")
        antwoord = self.antwoorden.pop(0)
        if isinstance(antwoord, Exception):
            raise antwoord
        return antwoord  # type: ignore[no-any-return]


def _aangenomen(provider_id: str, verdict: Verdict = Verdict.OPEN) -> Submission:
    return Submission(provider_id=provider_id, verdict=verdict, provider_status=str(verdict))


class PinstartViaDeStekkerTests(FrozenTimeMixin, PosIdempotencyFixture):
    def setUp(self) -> None:
        super().setUp()
        self.nep = _NepAanbieder()
        self.terminal.provider = "nep"
        self.terminal.save(update_fields=["provider"])
        for patcher in (patch.dict(PROVIDERS, {"nep": self.nep}), patch(_CLIENT)):
            mock = patcher.start()
            self.addCleanup(patcher.stop)
        self.mollie_cls = mock

    def tearDown(self) -> None:
        # Welke aanbieder ook: Mollie wordt hier nooit aangesproken.
        self.mollie_cls.assert_not_called()
        super().tearDown()

    def test_start_loopt_in_vaste_volgorde_door_de_stekker(self) -> None:
        key = uuid4()
        self.nep.antwoorden = [_aangenomen("nep_1")]

        payment = self._call(key)

        self.assertEqual(self.nep.gevraagd, ["open_session", "terminal_occupied", f"submit:{key}"])
        self.assertEqual(payment.mollie_payment_id, "nep_1")
        self.assertEqual(pin_attempt_state(payment), PinAttemptState.ON_TERMINAL)

    def test_zonder_sleutel_geen_record_en_geen_opdracht(self) -> None:
        self.nep.zonder_sleutel = True

        with self.assertRaises(ImproperlyConfigured):
            self._call(uuid4())

        self.assertEqual(self.nep.gevraagd, ["open_session"])
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_onbekende_aanbieder_geen_record_en_geen_enkele_aanroep(self) -> None:
        self.terminal.provider = "bestaat_niet"
        self.terminal.save(update_fields=["provider"])

        with self.assertRaises(ImproperlyConfigured):
            self._call(uuid4())

        self.assertEqual(self.nep.gevraagd, [])
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_bezette_terminal_geen_record_en_geen_opdracht(self) -> None:
        self.nep.bezet = True

        with self.assertRaisesMessage(PosPaymentError, "nog bezig met de vorige betaling"):
            self._call(uuid4())

        self.assertEqual(self.nep.gevraagd, ["open_session", "terminal_occupied"])
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_definitieve_afwijzing_landt_als_mislukt_en_opent_de_bestelling(self) -> None:
        oude_key, nieuwe_key = uuid4(), uuid4()
        self.nep.antwoorden = [
            TerminalSubmitError("terminal bezet", definitive=True),
            _aangenomen("nep_2"),
        ]

        with self.assertRaises(PosPaymentError):
            self._call(oude_key)
        payment = self._call(nieuwe_key)

        afgewezen = Payment.objects.get(idempotency_key=str(oude_key))
        self.assertEqual(pin_attempt_state(afgewezen), PinAttemptState.FAILED)
        self.assertEqual(afgewezen.provider_creation_status, "rejected")
        self.assertEqual(payment.mollie_payment_id, "nep_2")
        self.assertIn(f"submit:{nieuwe_key}", self.nep.gevraagd)

    def test_onzekere_verzending_blijft_leven_en_wordt_met_dezelfde_sleutel_herhaald(self) -> None:
        """Regel 3: een onzekere verzending wordt nooit als afgewezen geboekt."""
        oude_key = uuid4()
        self.nep.antwoorden = [
            TerminalSubmitError("geen antwoord", definitive=False),
            _aangenomen("nep_3"),
        ]

        with self.assertRaises(PosPaymentError):
            self._call(oude_key)
        onzeker = Payment.objects.get(idempotency_key=str(oude_key))
        self.assertEqual(pin_attempt_state(onzeker), PinAttemptState.UNCERTAIN_SENT)
        payment = self._call(uuid4())

        self.assertEqual(payment.pk, onzeker.pk)
        self.assertEqual(self.nep.gevraagd.count(f"submit:{oude_key}"), 2)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_venster_van_de_aanbieder_bepaalt_tot_wanneer_er_wordt_herhaald(self) -> None:
        """Na Mollie's uur zou de sleutel vervallen zijn; deze aanbieder houdt hem 24 uur."""
        oude_key = uuid4()
        self.nep.antwoorden = [
            TerminalSubmitError("geen antwoord", definitive=False),
            _aangenomen("nep_4"),
        ]
        with self.assertRaises(PosPaymentError):
            self._call(oude_key)
        Payment.objects.filter(idempotency_key=str(oude_key)).update(
            created_at=timezone.now() - timedelta(hours=3)
        )

        self._call(uuid4())

        self.assertEqual(self.nep.gevraagd.count(f"submit:{oude_key}"), 2)

    def test_replay_van_een_dode_opdracht_start_een_verse(self) -> None:
        oude_key, nieuwe_key = uuid4(), uuid4()
        self.nep.antwoorden = [
            TerminalSubmitError("geen antwoord", definitive=False),
            _aangenomen("nep_oud", Verdict.EXPIRED),
            _aangenomen("nep_vers"),
        ]

        with self.assertRaises(PosPaymentError):
            self._call(oude_key)
        payment = self._call(nieuwe_key)

        oud = Payment.objects.get(idempotency_key=str(oude_key))
        self.assertEqual(pin_attempt_state(oud), PinAttemptState.EXPIRED)
        self.assertEqual(oud.mollie_payment_id, "nep_oud")
        self.assertEqual(payment.mollie_payment_id, "nep_vers")
