"""De toestand "mens moet kijken": een niet bevestigde pinpoging (CCV_3c).

Zegt de aanbieder dat hij de uitkomst zelf niet weet, dan gaat de poging opzij en blijft
hij leven. Niets wordt als betaald geboekt; een late uitspraak kan nog landen.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

from django.db import connection
from django.test import SimpleTestCase
from django.utils import timezone

from payments.models import LIVE_PAYMENT_INTENT_Q, Payment, PinAttemptEvent
from payments.payment_landing import land_pos_verdict
from payments.pin_attempt import LIVE_STATES, PinAttemptState, Verdict, pin_attempt_state
from payments.pin_attempt_log import ALLOWED_TRANSITIONS, SOURCE_POLL, SOURCE_WEBHOOK
from payments.tests_land_pos_verdict import PinOpNeutraalKenmerk

_S = PinAttemptState
_NU = datetime(2026, 11, 23, 9, 0)


class ToestandAfleidenTests(SimpleTestCase):
    def toestand(self, status: str, creation: str = "submitted", **extra: object) -> _S:
        return pin_attempt_state(
            SimpleNamespace(status=status, provider_creation_status=creation, **extra)
        )

    def test_levende_poging_met_tijdstempel_is_mens_moet_kijken(self) -> None:
        self.assertIs(self.toestand("pending", pos_needs_human_at=_NU), _S.NEEDS_HUMAN)
        self.assertIn(_S.NEEDS_HUMAN, LIVE_STATES)

    def test_een_eindstatus_wint_altijd_van_het_tijdstempel(self) -> None:
        for status, verwacht in (
            ("paid", _S.PAID),
            ("refunded", _S.PAID),
            ("failed", _S.FAILED),
            ("cancelled", _S.CANCELLED),
            ("expired", _S.EXPIRED),
        ):
            with self.subTest(status=status):
                self.assertIs(self.toestand(status, pos_needs_human_at=_NU), verwacht)

    def test_zonder_tijdstempel_is_elke_bestaande_toestand_ongewijzigd(self) -> None:
        for status, creation, verwacht in (
            ("pending", "reserved", _S.RESERVED),
            ("pending", "ambiguous", _S.UNCERTAIN_SENT),
            ("pending", "submitted", _S.ON_TERMINAL),
            ("pending", "", _S.ON_TERMINAL),
            ("iets_onbekends", "submitted", _S.UNCERTAIN_SENT),
            ("paid", "submitted", _S.PAID),
            ("failed", "rejected", _S.FAILED),
        ):
            for extra in ({}, {"pos_needs_human_at": None}):
                with self.subTest(status=status, creation=creation, extra=extra):
                    self.assertIs(self.toestand(status, creation, **extra), verwacht)

    def test_overgangen_van_en_naar_mens_moet_kijken_staan_in_de_tabel(self) -> None:
        self.assertIn((_S.ON_TERMINAL, _S.NEEDS_HUMAN), ALLOWED_TRANSITIONS)
        for eind in (_S.PAID, _S.FAILED, _S.CANCELLED, _S.EXPIRED):
            self.assertIn((_S.NEEDS_HUMAN, eind), ALLOWED_TRANSITIONS)


class NietBevestigdTests(PinOpNeutraalKenmerk):
    def meld(self, source: str = SOURCE_POLL) -> bool:
        return land_pos_verdict(self.payment, Verdict.NEEDS_HUMAN, source=source)

    def laatste_regel(self) -> PinAttemptEvent:
        regel: PinAttemptEvent = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).latest(
            "pk"
        )
        return regel

    def test_niet_bevestigd_gaat_opzij_blijft_leven_en_boekt_niets(self) -> None:
        bestelling_voor = self.stand()[1]

        self.assertIs(self.meld(), True)

        self.assertEqual(self.stand(), ("pending", bestelling_voor))
        self.assertIsNotNone(self.payment.pos_needs_human_at)
        self.assertIsNotNone(self.payment.pos_set_aside_at)
        self.assertIsNone(self.payment.paid_at)
        self.assertIs(pin_attempt_state(self.payment), _S.NEEDS_HUMAN)

    def test_logboek_krijgt_een_verwachte_overgang_met_de_uitspraak(self) -> None:
        self.meld(SOURCE_WEBHOOK)

        regel = self.laatste_regel()

        self.assertEqual(
            (regel.from_state, regel.to_state, regel.source, regel.verdict, regel.unexpected),
            ("on_terminal", "needs_human", "webhook", "needs_human", False),
        )

    def test_tweede_melding_verandert_niets_en_het_eerste_tijdstip_blijft(self) -> None:
        self.meld()
        self.payment.refresh_from_db()
        eerste = self.payment.pos_needs_human_at
        regels = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count()

        self.assertIs(self.meld(), False)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.pos_needs_human_at, eerste)
        self.assertEqual(PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count(), regels)

    def test_al_opzij_gezet_houdt_zijn_eerdere_tijdstip(self) -> None:
        eerder = timezone.now().replace(year=2026, month=1, day=5)
        Payment.objects.filter(pk=self.payment.pk).update(pos_set_aside_at=eerder)

        self.meld()

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.pos_set_aside_at, eerder)

    def test_late_betaald_landt_alsnog(self) -> None:
        """Regel 6: niet bevestigd is geen einde."""
        self.meld()

        self.assertIs(land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_WEBHOOK), True)

        self.assertEqual(self.stand(), ("paid", "completed"))
        regel = self.laatste_regel()
        self.assertEqual(
            (regel.from_state, regel.to_state, regel.unexpected), ("needs_human", "paid", False)
        )

    def test_late_mislukt_maakt_de_poging_dood(self) -> None:
        self.meld()

        self.assertIs(land_pos_verdict(self.payment, Verdict.FAILED, source=SOURCE_WEBHOOK), True)

        self.assertEqual(self.stand(), ("failed", "failed"))
        self.assertEqual(self.laatste_regel().from_state, "needs_human")

    def test_betaalde_of_dode_betaling_wordt_niet_alsnog_niet_bevestigd(self) -> None:
        land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)

        self.assertIs(self.meld(), False)

        self.payment.refresh_from_db()
        self.assertIsNone(self.payment.pos_needs_human_at)

    def test_niet_bevestigde_poging_blokkeert_geen_nieuwe_pin_op_de_bestelling(self) -> None:
        self.meld()

        levend = Payment.objects.filter(LIVE_PAYMENT_INTENT_Q, order=self.order)
        self.assertFalse(levend.exists())
        nieuw = Payment.objects.create(
            order=self.order,
            amount=Decimal("6.00"),
            status="pending",
            method="pointofsale",
            provider_creation_status=Payment.PROVIDER_CREATION_RESERVED,
            intent_tenant_id=self.tenant.pk,
            idempotency_key="tweede-poging",
        )
        self.assertIsNotNone(nieuw.pk)

    def test_andere_bakkerij_ziet_de_niet_bevestigde_betaling_niet(self) -> None:
        self.meld()

        van_ander = Payment.objects.filter(
            order__tenant=self.other_tenant, pos_needs_human_at__isnull=False
        )
        self.assertFalse(van_ander.exists())

    def test_vorige_versie_kan_nog_een_betaling_aanmaken(self) -> None:
        nu = timezone.now()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO payments_payment (order_id, status, amount, purpose, method, "
                "metadata, provider_creation_status, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [self.order.pk, "failed", "1.00", "order", "ideal", "{}", "", nu, nu],
            )

        self.assertIsNone(Payment.objects.get(order=self.order, method="ideal").pos_needs_human_at)
