"""Losse gastmails in de queue (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_14b).

Na commit, stabiele sleutels (de herinnering per stempel), en "staat aan" na een
geslaagde klik. Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from unittest.mock import patch

from notifications.tests_guest_activation_mails import GuestMailFixture
from recurring_orders.services.guest_activation import activate_new_guest
from recurring_orders.services.guest_activation_mail import (
    MAIL_DONE,
    MAIL_REMINDER,
    enqueue_guest_activation_mail,
)

_ENQUEUE = "recurring_orders.services.guest_activation_mail.enqueue"


class EnqueueGuestActivationMailTests(GuestMailFixture):
    """Na commit, stabiele sleutels, en staat-aan na een geslaagde klik."""

    def test_staat_aan_gaat_de_queue_in_na_activeren(self) -> None:
        with patch(_ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            activate_new_guest(
                self.intent, first_name="Sanne", last_name="", password="Brood-Bakken-2026!"
            )

        soorten = [c.kwargs["mail_type"] for c in enqueue.call_args_list]
        self.assertIn("recurring_activation_done", soorten)

    def test_herinneringssleutel_draagt_de_stempel(self) -> None:
        with patch(_ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(enqueue_guest_activation_mail(self.intent, MAIL_REMINDER))

        sleutel = enqueue.call_args.kwargs["idempotency_key"]
        self.assertEqual(
            sleutel, f"guest-activation-reminder:{self.intent.pk}:{self.intent.activation_stamp}"
        )

    def test_zonder_adres_niets(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self.intent.refresh_from_db()

        with patch(_ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(enqueue_guest_activation_mail(self.intent, MAIL_DONE))
        enqueue.assert_not_called()
