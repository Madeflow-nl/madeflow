"""Een niet bevestigde pinbetaling afhandelen door de eigenaar (CCV_3d)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser, User

from core.models import ActivityLog, TenantStaff
from payments.models import Payment, PinAttemptEvent
from payments.payment_landing import land_pos_verdict
from payments.pin_attempt import Verdict
from payments.pin_attempt_log import SOURCE_POLL
from payments.services_pin_unconfirmed import (
    UnconfirmedPinError,
    confirm_unconfirmed_pin,
    unconfirmed_pin_payments,
    write_off_unconfirmed_pin,
)
from payments.tests_land_pos_verdict import PinOpNeutraalKenmerk


class _NietBevestigd(PinOpNeutraalKenmerk):
    def setUp(self) -> None:
        super().setUp()
        land_pos_verdict(self.payment, Verdict.NEEDS_HUMAN, source=SOURCE_POLL)
        self.payment.refresh_from_db()

    def medewerker(self, rol: str, **velden: Any) -> User:
        user = User.objects.create_user(username=f"{rol}-{User.objects.count()}")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=rol, **velden)
        return user

    def laatste_regel(self) -> PinAttemptEvent:
        regel: PinAttemptEvent = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).latest(
            "pk"
        )
        return regel


class AfhandelenDoorEigenaarTests(_NietBevestigd):
    def test_bevestigen_maakt_de_betaling_betaald_en_rondt_de_bestelling_af(self) -> None:
        confirm_unconfirmed_pin(self.payment, actor=self.user)

        self.assertEqual(self.stand(), ("paid", "completed"))
        self.assertIsNotNone(self.payment.paid_at)
        regel = self.laatste_regel()
        self.assertEqual(
            (regel.from_state, regel.to_state, regel.source, regel.unexpected),
            ("needs_human", "paid", "owner", False),
        )
        self.assertEqual(regel.detail, {"reason": "owner_confirmed"})

    def test_afschrijven_maakt_de_betaling_mislukt(self) -> None:
        write_off_unconfirmed_pin(self.payment, actor=self.user)

        self.assertEqual(self.stand(), ("failed", "failed"))
        self.assertIsNone(self.payment.paid_at)
        regel = self.laatste_regel()
        self.assertEqual((regel.to_state, regel.source), ("failed", "owner"))
        self.assertEqual(regel.detail, {"reason": "owner_written_off"})

    def test_beide_acties_staan_met_de_eigenaar_in_het_activiteitenlog(self) -> None:
        confirm_unconfirmed_pin(self.payment, actor=self.user)

        log = ActivityLog.objects.filter(
            tenant=self.tenant, action="pin_niet_bevestigd_betaald", target_id=self.payment.pk
        ).get()
        self.assertEqual(log.actor, self.user)
        self.assertEqual(log.changes["bedrag"], str(self.payment.amount))

    def test_tweede_keer_afhandelen_wordt_geweigerd(self) -> None:
        confirm_unconfirmed_pin(self.payment, actor=self.user)

        with self.assertRaises(UnconfirmedPinError):
            write_off_unconfirmed_pin(self.payment, actor=self.user)

        self.assertEqual(self.stand(), ("paid", "completed"))

    def test_het_object_van_de_aanroeper_volgt_de_nieuwe_stand(self) -> None:
        confirm_unconfirmed_pin(self.payment, actor=self.user)

        self.assertEqual(self.payment.status, "paid")


class WieMagAfhandelenTests(_NietBevestigd):
    def assert_geweigerd(self, actor: Any) -> None:
        for actie in (confirm_unconfirmed_pin, write_off_unconfirmed_pin):
            with self.subTest(actie=actie.__name__), self.assertRaises(UnconfirmedPinError):
                actie(self.payment, actor=actor)
        self.assertEqual(self.stand()[0], "pending")
        self.assertIsNotNone(self.payment.pos_needs_human_at)
        self.assertFalse(
            ActivityLog.objects.filter(action__startswith="pin_niet_bevestigd").exists()
        )

    def test_kassier_bakker_en_medewerker_worden_geweigerd(self) -> None:
        for rol in (TenantStaff.ROLE_CASHIER, TenantStaff.ROLE_EMPLOYEE, TenantStaff.ROLE_BAKER):
            with self.subTest(rol=rol):
                self.assert_geweigerd(self.medewerker(rol))

    def test_eigenaar_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        self.assert_geweigerd(self.other_user)

    def test_uitgeschakelde_eigenaar_wordt_geweigerd(self) -> None:
        self.assert_geweigerd(self.medewerker(TenantStaff.ROLE_OWNER, is_active=False))

    def test_zonder_actor_of_niet_ingelogd_wordt_geweigerd(self) -> None:
        self.assert_geweigerd(None)
        self.assert_geweigerd(AnonymousUser())


class AlleenNietBevestigdTests(PinOpNeutraalKenmerk):
    def test_lopende_betaalde_en_dode_betaling_worden_geweigerd(self) -> None:
        with self.assertRaises(UnconfirmedPinError):
            confirm_unconfirmed_pin(self.payment, actor=self.user)
        self.assertEqual(self.stand()[0], "pending")

        land_pos_verdict(self.payment, Verdict.FAILED, source=SOURCE_POLL)
        with self.assertRaises(UnconfirmedPinError):
            confirm_unconfirmed_pin(self.payment, actor=self.user)
        self.assertEqual(self.stand()[0], "failed")

    def test_betaling_die_geen_pin_is_wordt_geweigerd(self) -> None:
        land_pos_verdict(self.payment, Verdict.NEEDS_HUMAN, source=SOURCE_POLL)
        Payment.objects.filter(pk=self.payment.pk).update(method="ideal")

        with self.assertRaises(UnconfirmedPinError):
            confirm_unconfirmed_pin(self.payment, actor=self.user)

        self.assertEqual(self.stand()[0], "pending")


class LijstNietBevestigdTests(_NietBevestigd):
    def test_lijst_bevat_alleen_de_eigen_niet_bevestigde_betalingen(self) -> None:
        self.assertEqual(list(unconfirmed_pin_payments(self.tenant)), [self.payment])
        self.assertEqual(list(unconfirmed_pin_payments(self.other_tenant)), [])

    def test_afgehandelde_betaling_verdwijnt_uit_de_lijst(self) -> None:
        write_off_unconfirmed_pin(self.payment, actor=self.user)

        self.assertEqual(list(unconfirmed_pin_payments(self.tenant)), [])
