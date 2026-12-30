"""Neutraal landen van een pinuitspraak (ADR-0020 regel 7, CCV_3a).

Een toonbankverkoop met een pin van een aanbieder op het neutrale kenmerk; de uitspraak
landt via ``land_pos_verdict``. Kenmerken zijn verzonnen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.pin_sale import start_pin_sale
from kassa.tests_pin_betaalwijze import _NepCcv
from kassa.tests_services_pin_sale import _PinFixtureMixin
from orders.models import Order
from payments.models import Payment, PinAttemptEvent
from payments.payment_landing import land_pos_verdict
from payments.pin_attempt import Verdict
from payments.pin_attempt_log import SOURCE_POLL, SOURCE_WEBHOOK
from payments.terminal_providers import PROVIDERS


class PinOpNeutraalKenmerk(_PinFixtureMixin, TwoTenantTestCase):
    """Een lopende pin op een toonbankverkoop, gestart via de neppe tweede aanbieder."""

    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.terminal.provider = "ccv"
        self.terminal.save(update_fields=["provider"])
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=self.terminal,
        )
        patcher = patch.dict(PROVIDERS, {"ccv": _NepCcv()})
        patcher.start()
        self.addCleanup(patcher.stop)
        result = start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(2),
            idempotency_key=uuid4(),
            webhook_url="https://kassa.landen.example/api/payments/webhook/",
        )
        self.order: Order = result.order
        self.payment: Payment = result.payment

    def stand(self) -> tuple[str, str]:
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        return self.payment.status, self.order.status

    def overgangen(self) -> list[tuple[str, str, str, str]]:
        return [
            (r.from_state, r.to_state, r.source, r.verdict)
            for r in PinAttemptEvent.objects.filter(
                payment_id=self.payment.pk, kind=PinAttemptEvent.KIND_TRANSITION
            ).order_by("pk")
        ]


class LandPosVerdictTests(PinOpNeutraalKenmerk):
    def test_betaald_rondt_de_toonbankverkoop_af_en_schrijft_een_logboekregel(self) -> None:
        geland = land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)

        self.assertIs(geland, True)
        self.assertEqual(self.stand(), ("paid", "completed"))
        self.assertIsNotNone(self.payment.paid_at)
        self.assertEqual(self.overgangen()[-1], ("on_terminal", "paid", "poll", "paid"))

    def test_dode_uitspraak_zet_de_bijbehorende_status_en_laat_de_bestelling_mislukken(
        self,
    ) -> None:
        for verdict, status in (
            (Verdict.FAILED, "failed"),
            (Verdict.CANCELLED, "cancelled"),
            (Verdict.EXPIRED, "expired"),
        ):
            with self.subTest(verdict=verdict):
                Payment.objects.filter(pk=self.payment.pk).update(status="pending")
                Order.objects.filter(pk=self.order.pk).update(
                    status="pending", payment_failed_at=None
                )
                self.payment.refresh_from_db()

                geland = land_pos_verdict(self.payment, verdict, source=SOURCE_WEBHOOK)

                self.assertIs(geland, True)
                self.assertEqual(self.stand(), (status, "failed"))
                self.assertIsNone(self.payment.paid_at)
                self.assertIsNotNone(self.order.payment_failed_at)
                self.assertEqual(
                    self.overgangen()[-1], ("on_terminal", status, "webhook", str(verdict))
                )

    def test_open_en_toegezegd_veranderen_niets_en_schrijven_niets(self) -> None:
        voor = self.stand()
        regels = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count()

        for verdict in (Verdict.OPEN, Verdict.AUTHORIZED):
            with self.subTest(verdict=verdict):
                self.assertIs(land_pos_verdict(self.payment, verdict, source=SOURCE_POLL), False)

        self.assertEqual(self.stand(), voor)
        self.assertEqual(PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count(), regels)

    def test_betaald_is_een_eindpunt_bij_elke_latere_uitspraak(self) -> None:
        """Regel 1."""
        land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)
        betaald_op = self.payment.paid_at
        aantal = len(self.overgangen())

        for verdict in (Verdict.FAILED, Verdict.CANCELLED, Verdict.EXPIRED, Verdict.PAID):
            with self.subTest(verdict=verdict):
                self.assertIs(land_pos_verdict(self.payment, verdict, source=SOURCE_POLL), False)

        self.assertEqual(self.stand(), ("paid", "completed"))
        self.assertEqual(self.payment.paid_at, betaald_op)
        self.assertEqual(len(self.overgangen()), aantal)

    def test_dode_betaling_wordt_niet_alsnog_betaald_maar_gelogd(self) -> None:
        """Zelfde gedrag als het Mollie-pad; het open punt in ADR-0020 blijft open."""
        land_pos_verdict(self.payment, Verdict.FAILED, source=SOURCE_POLL)

        with self.assertLogs("payments.payment_landing", "INFO") as log:
            geland = land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_WEBHOOK)

        self.assertIs(geland, False)
        self.assertEqual(self.stand(), ("failed", "failed"))
        self.assertIn("pos_verdict_ignored", " ".join(log.output))

    def test_opzij_gezet_en_daarna_betaald_landt_alsnog(self) -> None:
        """Regel 6."""
        Payment.objects.filter(pk=self.payment.pk).update(pos_set_aside_at=timezone.now())

        self.assertIs(land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_WEBHOOK), True)

        self.assertEqual(self.stand(), ("paid", "completed"))

    def test_verouderd_object_kan_een_betaalde_betaling_niet_overschrijven(self) -> None:
        verouderd = Payment.objects.get(pk=self.payment.pk)
        land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)

        self.assertIs(land_pos_verdict(verouderd, Verdict.FAILED, source=SOURCE_POLL), False)

        self.assertEqual(self.stand(), ("paid", "completed"))

    def test_het_object_van_de_aanroeper_volgt_de_nieuwe_stand(self) -> None:
        land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)

        self.assertEqual(self.payment.status, "paid")
        self.assertIsNotNone(self.payment.paid_at)


class AlleenEenPinVanEenBestellingTests(PinOpNeutraalKenmerk):
    def test_online_betaling_landt_hier_niet(self) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(method="ideal")
        self.payment.refresh_from_db()

        with self.assertRaises(ValueError):
            land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)

        self.assertEqual(self.stand()[0], "pending")

    def test_methode_die_intussen_veranderde_landt_niet(self) -> None:
        """De rij op slot is de waarheid, niet het object van de aanroeper."""
        Payment.objects.filter(pk=self.payment.pk).update(method="bitcoin")

        with self.assertRaises(ValueError):
            land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)

        self.assertEqual(self.stand()[0], "pending")

    def test_betaling_zonder_bestelling_landt_niet(self) -> None:
        los: Any = Payment(amount=Decimal("1.00"), method="pointofsale", status="pending")

        with self.assertRaises(ValueError):
            land_pos_verdict(los, Verdict.PAID, source=SOURCE_POLL)
