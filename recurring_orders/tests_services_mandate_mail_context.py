"""Mailcontext van machtigingmails volgt de vaste bestelling (COMMIT_78C001)."""

from __future__ import annotations

from unittest.mock import patch

from django.test import override_settings

from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.services.mandate import machtiging_mailcontext, na_commit_machtigingmail
from recurring_orders.tests_services_vaste_bestelling_mail import _MailBase


@override_settings(MAIL_CONTEXT_EMISSION=True)
class MandateMailContextTests(_MailBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="fr")
        self.schedule.refresh_from_db()
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_PENDING,
        )

    def test_context_follows_schedule_and_reuses_the_event(self) -> None:
        eerste = machtiging_mailcontext(self.mandate, "sleutel:1", "klant@example.com")
        tweede = machtiging_mailcontext(self.mandate, "sleutel:1", "klant@example.com")
        assert eerste is not None and tweede is not None
        self.assertEqual((eerste.language, eerste.pk), ("fr", tweede.pk))

    def test_enqueue_waits_for_commit_and_carries_the_context(self) -> None:
        with patch("recurring_orders.services.mandate.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                na_commit_machtigingmail(
                    self.mandate,
                    mail_type="recurring_mandate_request",
                    recipient="klant@example.com",
                    context_ids={"mandate_id": self.mandate.pk},
                    idempotency_key="sleutel:2",
                )
            enqueue.assert_not_called()
            for callback in callbacks:
                callback()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["communication_context"].language, "fr")
        self.assertEqual(kwargs["communication_context"].event_key, kwargs["idempotency_key"])

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_gives_no_context(self) -> None:
        self.assertIsNone(machtiging_mailcontext(self.mandate, "sleutel:3", "klant@example.com"))
