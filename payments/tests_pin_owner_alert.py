"""Meldingen voor de eigenaar over een pin die aandacht vraagt (CCV_5b)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from payments.ccv_cleanup import REASON_PENDING_TOO_LONG
from payments.models import Payment, PinAttemptEvent
from payments.payment_landing import land_pos_verdict
from payments.pin_alerts import ALERT_PAID_AFTER_DEAD, ALERT_UNCONFIRMED
from payments.pin_attempt import Verdict
from payments.pin_attempt_log import SOURCE_POLL, SOURCE_WEBHOOK
from payments.services_pin_unconfirmed import confirm_unconfirmed_pin, write_off_unconfirmed_pin
from payments.tests_check_pending_ccv import _Opruimen
from payments.tests_land_pos_verdict import PinOpNeutraalKenmerk


class _MetMeldingen(PinOpNeutraalKenmerk):
    def open_meldingen(self, soort: str) -> list[Alert]:
        return list(Alert.objects.filter(alert_type=soort, is_read=False))


class NietBevestigdMeldingTests(_MetMeldingen):
    def meld(self) -> None:
        land_pos_verdict(self.payment, Verdict.NEEDS_HUMAN, source=SOURCE_POLL)

    def test_niet_bevestigd_geeft_een_melding_met_bedrag_en_bestelnummer(self) -> None:
        self.meld()

        (melding,) = self.open_meldingen(ALERT_UNCONFIRMED)
        self.assertEqual(melding.tenant, self.tenant)
        self.assertEqual(melding.related_object_id, self.payment.pk)
        self.assertEqual(melding.link, reverse("orders:pin_niet_bevestigd"))
        self.assertIn(str(self.order.order_number), melding.title)
        self.assertIn(f"{self.payment.amount:.2f}".replace(".", ","), melding.message)
        self.assertIn("niet als betaald", melding.message)

    def test_tweede_keer_niet_bevestigd_geeft_geen_tweede_melding(self) -> None:
        self.meld()
        self.meld()

        self.assertEqual(len(self.open_meldingen(ALERT_UNCONFIRMED)), 1)

    def test_melding_sluit_als_de_betaling_alsnog_een_uitkomst_krijgt(self) -> None:
        for verdict in (Verdict.PAID, Verdict.FAILED):
            with self.subTest(verdict=verdict):
                Payment.objects.filter(pk=self.payment.pk).update(
                    status="pending", pos_needs_human_at=None
                )
                self.payment.refresh_from_db()
                self.meld()

                land_pos_verdict(self.payment, verdict, source=SOURCE_WEBHOOK)

                self.assertEqual(self.open_meldingen(ALERT_UNCONFIRMED), [])

    def test_melding_sluit_na_afhandelen_door_de_eigenaar(self) -> None:
        for actie in (confirm_unconfirmed_pin, write_off_unconfirmed_pin):
            with self.subTest(actie=actie.__name__):
                Payment.objects.filter(pk=self.payment.pk).update(
                    status="pending", pos_needs_human_at=None
                )
                self.payment.refresh_from_db()
                self.meld()

                actie(self.payment, actor=self.user)

                self.assertEqual(self.open_meldingen(ALERT_UNCONFIRMED), [])

    def test_andere_bakkerij_ziet_de_melding_niet(self) -> None:
        self.meld()

        self.assertFalse(Alert.objects.filter(tenant=self.other_tenant).exists())

    def test_mislukte_melding_houdt_het_landen_niet_tegen(self) -> None:
        with (
            patch("alerts.models.Alert.objects.create", side_effect=RuntimeError("stuk")),
            self.assertLogs("payments.pin_alerts", "ERROR"),
        ):
            geland = land_pos_verdict(self.payment, Verdict.NEEDS_HUMAN, source=SOURCE_POLL)

        self.assertIs(geland, True)
        self.payment.refresh_from_db()
        self.assertIsNotNone(self.payment.pos_needs_human_at)


class GeldOpDodeBetalingTests(_MetMeldingen):
    def test_betaald_op_een_dode_betaling_geeft_een_melding_en_boekt_niets(self) -> None:
        for verdict in (Verdict.FAILED, Verdict.CANCELLED, Verdict.EXPIRED):
            with self.subTest(verdict=verdict):
                Alert.objects.all().delete()
                Payment.objects.filter(pk=self.payment.pk).update(status="pending")
                self.payment.refresh_from_db()
                land_pos_verdict(self.payment, verdict, source=SOURCE_POLL)

                geland = land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_WEBHOOK)

                self.assertIs(geland, False)
                self.assertNotEqual(self.stand()[0], "paid")
                (melding,) = self.open_meldingen(ALERT_PAID_AFTER_DEAD)
                self.assertIn("staat niet als betaald", melding.message)

    def test_herhaalde_melding_van_de_aanbieder_maakt_geen_stapel(self) -> None:
        land_pos_verdict(self.payment, Verdict.FAILED, source=SOURCE_POLL)

        for _ in range(3):
            land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_WEBHOOK)

        self.assertEqual(len(self.open_meldingen(ALERT_PAID_AFTER_DEAD)), 1)

    def test_betaald_op_een_al_betaalde_betaling_geeft_geen_melding(self) -> None:
        land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_POLL)

        land_pos_verdict(self.payment, Verdict.PAID, source=SOURCE_WEBHOOK)

        self.assertEqual(self.open_meldingen(ALERT_PAID_AFTER_DEAD), [])

    def test_mislukt_op_een_dode_betaling_geeft_geen_melding(self) -> None:
        land_pos_verdict(self.payment, Verdict.CANCELLED, source=SOURCE_POLL)

        land_pos_verdict(self.payment, Verdict.FAILED, source=SOURCE_WEBHOOK)

        self.assertEqual(self.open_meldingen(ALERT_PAID_AFTER_DEAD), [])


class LangPendingTests(_Opruimen):
    bedrag = "9.00"  # blijft pending tot de klok van de nagebootste CCV vooruit gaat

    def maak_oud(self, minuten: int) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=minuten)
        )

    def test_langer_dan_een_kwartier_pending_wordt_niet_bevestigd_met_een_melding(self) -> None:
        self.maak_oud(16)

        self.ronde()

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        self.assertIsNotNone(self.payment.pos_needs_human_at)
        self.assertIsNotNone(self.payment.pos_set_aside_at)
        regel = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).latest("pk")
        self.assertEqual((regel.to_state, regel.source), ("needs_human", "cleanup"))
        self.assertEqual(regel.detail, {"reason": REASON_PENDING_TOO_LONG})
        self.assertEqual(Alert.objects.filter(alert_type=ALERT_UNCONFIRMED).count(), 1)

    def test_korter_dan_een_kwartier_pending_blijft_gewoon_wachten(self) -> None:
        """Dossiercase R1B: geen eigen korte timer; de terminal mag zijn tijd nemen."""
        self.maak_oud(14)

        self.ronde()

        self.payment.refresh_from_db()
        self.assertIsNone(self.payment.pos_needs_human_at)
        self.assertFalse(Alert.objects.filter(alert_type=ALERT_UNCONFIRMED).exists())

    def test_volgende_rondes_maken_geen_tweede_melding_en_geen_tweede_regel(self) -> None:
        self.maak_oud(20)
        self.ronde()
        regels = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count()

        self.ronde()
        self.ronde()

        self.assertEqual(Alert.objects.filter(alert_type=ALERT_UNCONFIRMED).count(), 1)
        self.assertEqual(PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count(), regels)

    def test_komt_het_geld_daarna_alsnog_dan_landt_het_en_sluit_de_melding(self) -> None:
        self.maak_oud(20)
        self.ronde()
        self.ccv.advance(timedelta(seconds=10))

        self.ronde()

        self.assertEqual(self.stand(), ("paid", "completed"))
        self.assertFalse(Alert.objects.filter(alert_type=ALERT_UNCONFIRMED, is_read=False).exists())
