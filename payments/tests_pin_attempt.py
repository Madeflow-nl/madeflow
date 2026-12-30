"""Het model van de pinpoging: levensloop, uitspraken en de stopbeslissing (ADR-0020)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from payments.models import Payment
from payments.pin_attempt import (
    DEAD,
    DEAD_STATES,
    LIVE_STATES,
    MONEY_COMMITTED,
    PinAttemptState,
    StopOutcome,
    Verdict,
    decide_stop,
    pin_attempt_state,
)


def _poging(status: str, creation: str = "") -> SimpleNamespace:
    return SimpleNamespace(status=status, provider_creation_status=creation)


class PinAttemptStateTests(SimpleTestCase):
    """Elke combinatie van de opgeslagen velden geeft precies één toestand."""

    def test_levende_poging_volgt_de_creatiestatus(self) -> None:
        verwacht = {
            "reserved": PinAttemptState.RESERVED,
            "ambiguous": PinAttemptState.UNCERTAIN_SENT,
            "submitted": PinAttemptState.ON_TERMINAL,
            "": PinAttemptState.ON_TERMINAL,  # legacy zonder intentieprotocol
        }
        for creation, toestand in verwacht.items():
            with self.subTest(creation=creation):
                self.assertEqual(pin_attempt_state(_poging("pending", creation)), toestand)

    def test_eindstatus_wint_van_elke_creatiestatus(self) -> None:
        verwacht = {
            "paid": PinAttemptState.PAID,
            "refunded": PinAttemptState.PAID,
            "failed": PinAttemptState.FAILED,
            "cancelled": PinAttemptState.CANCELLED,
            "expired": PinAttemptState.EXPIRED,
        }
        creaties = [waarde for waarde, _ in Payment.PROVIDER_CREATION_CHOICES] + [""]
        for status, toestand in verwacht.items():
            for creation in creaties:
                with self.subTest(status=status, creation=creation):
                    self.assertEqual(pin_attempt_state(_poging(status, creation)), toestand)

    def test_elke_opgeslagen_status_is_gedekt(self) -> None:
        """Komt er een status bij op ``Payment``, dan moet het model hem kennen."""
        for status, _label in Payment.STATUS_CHOICES:
            with self.subTest(status=status):
                toestand = pin_attempt_state(_poging(status, "submitted"))
                if status == "pending":
                    self.assertIn(toestand, LIVE_STATES)
                else:
                    self.assertNotIn(toestand, LIVE_STATES)

    def test_onbekende_of_lege_status_is_nooit_dood_of_betaald(self) -> None:
        for status in ("", "onbekend", "open", "authorized"):
            with self.subTest(status=status):
                toestand = pin_attempt_state(_poging(status, "submitted"))
                self.assertEqual(toestand, PinAttemptState.UNCERTAIN_SENT)
                self.assertIn(toestand, LIVE_STATES)

    def test_afgewezen_maar_weer_levend_staat_op_de_terminal(self) -> None:
        """Late webhook na een lokale afwijzing: de poging leeft weer (``adopt_lost_pos_response``)."""
        self.assertEqual(
            pin_attempt_state(_poging("pending", "rejected")), PinAttemptState.ON_TERMINAL
        )

    def test_levend_en_dood_overlappen_niet_en_betaald_is_geen_van_beide(self) -> None:
        self.assertFalse(LIVE_STATES & DEAD_STATES)
        self.assertNotIn(PinAttemptState.PAID, LIVE_STATES | DEAD_STATES)
        self.assertEqual(LIVE_STATES | DEAD_STATES | {PinAttemptState.PAID}, set(PinAttemptState))


class DecideStopTests(SimpleTestCase):
    """De stopbeslissing voor elk van de zeven uitspraken."""

    def test_geld_binnen_of_toegezegd_wordt_nooit_ingetrokken(self) -> None:
        for verdict in (Verdict.PAID, Verdict.AUTHORIZED):
            with self.subTest(verdict=verdict):
                cancel = MagicMock()
                self.assertEqual(decide_stop(verdict, cancel), StopOutcome.ALREADY_PAID)
                cancel.assert_not_called()

    def test_al_afgesloten_bij_de_aanbieder_wordt_niet_nog_eens_ingetrokken(self) -> None:
        for verdict in (Verdict.FAILED, Verdict.CANCELLED, Verdict.EXPIRED):
            with self.subTest(verdict=verdict):
                cancel = MagicMock()
                self.assertEqual(decide_stop(verdict, cancel), StopOutcome.ALREADY_DONE)
                cancel.assert_not_called()

    def test_open_en_intrekken_gelukt_is_ingetrokken(self) -> None:
        cancel = MagicMock(return_value=True)
        self.assertEqual(decide_stop(Verdict.OPEN, cancel), StopOutcome.CANCELLED)
        cancel.assert_called_once_with()

    def test_open_en_intrekken_geweigerd_is_opzij(self) -> None:
        cancel = MagicMock(return_value=False)
        self.assertEqual(decide_stop(Verdict.OPEN, cancel), StopOutcome.REFUSED)
        cancel.assert_called_once_with()

    def test_mens_moet_kijken_gaat_opzij_zonder_intrekken(self) -> None:
        cancel = MagicMock()
        self.assertEqual(decide_stop(Verdict.NEEDS_HUMAN, cancel), StopOutcome.REFUSED)
        cancel.assert_not_called()

    def test_fout_bij_intrekken_bubbelt_door(self) -> None:
        cancel = MagicMock(side_effect=OSError("aanbieder onbereikbaar"))
        with self.assertRaises(OSError):
            decide_stop(Verdict.OPEN, cancel)

    def test_elke_uitspraak_heeft_een_uitkomst(self) -> None:
        for verdict in Verdict:
            with self.subTest(verdict=verdict):
                self.assertIn(decide_stop(verdict, lambda: False), set(StopOutcome))

    def test_toegezegd_en_dood_overlappen_niet(self) -> None:
        self.assertFalse(MONEY_COMMITTED & DEAD)
        self.assertNotIn(Verdict.OPEN, MONEY_COMMITTED | DEAD)
        self.assertNotIn(Verdict.NEEDS_HUMAN, MONEY_COMMITTED | DEAD)
