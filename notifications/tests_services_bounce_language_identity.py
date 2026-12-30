"""Bounce-retry onderscheidt event en ontvanger, zonder taal in de sleutel (COMMIT_72)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from notifications.bounce_classification import classify_bounce
from notifications.delivery_events import record_delivery_event
from notifications.models import BounceRetry, EmailDeliveryLog
from notifications.services.bounce_identity import (
    is_retry_key_for,
    retry_key_for,
    send_key_for,
)
from notifications.services.bounce_retry import (
    build_retry_key,
    resolve_bounce_retry,
    schedule_bounce_retry,
)
from notifications.services.communication_context import vastleg_mailcontext

RBL = "your IP 1.2.3.4 is in RBL ... spamcop ..."
ORDER = {"order_id": 42}


class BounceIdentityTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.rbl = classify_bounce("550", RBL, "permanent")
        self.now: datetime = timezone.now()

    def context(self, key: str, adres: str, language: str = "fr", tenant: Any = None) -> Any:
        customer = self.customer if tenant is None else self.other_customer
        customer.language_preference = language
        customer.save(update_fields=["language_preference"])
        return vastleg_mailcontext(
            tenant=tenant or self.tenant, event_key=key, recipient=adres, customer=customer
        )

    def bounce(self, adres: str, context: Any = None) -> BounceRetry:
        row = schedule_bounce_retry(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=adres,
            context_ids=dict(ORDER),
            classification=self.rbl,
            now=self.now,
            communication_context=context,
        )
        assert row is not None
        return row

    def test_two_recipients_of_one_order_get_their_own_retry_state(self) -> None:
        klant = self.bounce("klant@example.nl", self.context("bevestiging:42", "klant@example.nl"))
        kopie = self.bounce("kopie@example.nl", self.context("bevestiging:42", "kopie@example.nl"))
        self.bounce("klant@example.nl", klant.communication_context)
        klant.refresh_from_db()
        kopie.refresh_from_db()
        self.assertNotEqual(klant.retry_key, kopie.retry_key)
        self.assertEqual((klant.attempts, kopie.attempts), (2, 1))
        self.assertNotEqual(build_retry_key(klant), build_retry_key(kopie))
        self.assertEqual(
            send_key_for(klant, 42),
            f"order_confirmation:ctx{klant.communication_context_id}:retry2",
        )

    def test_second_event_to_same_recipient_is_distinguishable(self) -> None:
        eerste = self.bounce("klant@example.nl", self.context("bevestiging:42", "klant@example.nl"))
        tweede = self.bounce("klant@example.nl", self.context("wijziging:42", "klant@example.nl"))
        self.assertNotEqual(eerste.pk, tweede.pk)
        self.assertNotIn("fr", eerste.retry_key)
        self.assertTrue(eerste.retry_key.startswith(f"{self.tenant.pk}:order_confirmation:ctx"))

    def test_legacy_row_is_recognised_and_not_duplicated(self) -> None:
        oud = self.bounce("klant@example.nl")
        self.assertEqual(oud.retry_key, f"{self.tenant.pk}:order_confirmation:42")
        weer = self.bounce("klant@example.nl")
        self.assertEqual((weer.pk, weer.attempts), (oud.pk, 2))
        self.assertEqual(BounceRetry.objects.count(), 1)
        self.assertEqual(build_retry_key(weer), "order_confirmation:42:retry2")

    def test_delivery_resolves_only_its_own_event_and_recipient(self) -> None:
        klant_ctx = self.context("bevestiging:42", "klant@example.nl")
        klant = self.bounce("klant@example.nl", klant_ctx)
        kopie = self.bounce("kopie@example.nl", self.context("bevestiging:42", "kopie@example.nl"))
        oud = self.bounce("oud@example.nl")
        self.assertTrue(
            resolve_bounce_retry(
                tenant=self.tenant,
                mail_type="order_confirmation",
                order_id=42,
                recipient="klant@example.nl",
                communication_context=klant_ctx,
            )
        )
        statuses = {
            row.pk: row.status
            for row in BounceRetry.objects.filter(pk__in=[klant.pk, kopie.pk, oud.pk])
        }
        self.assertEqual(statuses[klant.pk], BounceRetry.Status.RESOLVED)
        self.assertEqual(statuses[kopie.pk], BounceRetry.Status.SCHEDULED)
        self.assertEqual(statuses[oud.pk], BounceRetry.Status.SCHEDULED)

    def test_context_of_other_tenant_is_refused(self) -> None:
        vreemd = self.context("bevestiging:42", "klant@example.nl", tenant=self.other_tenant)
        with self.assertRaises(ValueError):
            retry_key_for(self.tenant, "order_confirmation", 42, vreemd)
        self.assertFalse(BounceRetry.objects.exists())

    def test_webhook_events_carry_the_context_into_the_ledger(self) -> None:
        contexts = {
            adres: self.context("bevestiging:42", adres)
            for adres in ("klant@example.nl", "kopie@example.nl")
        }
        for n, (adres, context) in enumerate(contexts.items()):
            record_delivery_event(
                tenant=self.tenant,
                event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
                recipient_email=adres,
                sender_domain="mail.example.nl",
                email_type="order_confirmation",
                order_id=42,
                provider_event_id=f"bounce-{n}",
                error_code="550",
                error_message=RBL,
                severity="permanent",
                communication_context_ref=context.pk,
            )
        rows = BounceRetry.objects.order_by("recipient")
        self.assertEqual(
            [row.communication_context for row in rows],
            [contexts["klant@example.nl"], contexts["kopie@example.nl"]],
        )
        record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="kopie@example.nl",
            sender_domain="mail.example.nl",
            email_type="order_confirmation",
            order_id=42,
            provider_event_id="delivered-1",
            communication_context_ref=contexts["kopie@example.nl"].pk,
        )
        self.assertEqual(
            [row.status for row in BounceRetry.objects.order_by("recipient")],
            [BounceRetry.Status.SCHEDULED, BounceRetry.Status.RESOLVED],
        )

    def test_retry_key_belongs_only_to_its_own_event(self) -> None:
        # COMMIT_73: enqueue accepteert naast de eventsleutel alleen deze vorm.
        eigen = self.context("bevestiging:42", "klant@example.nl")
        ander = self.context("wijziging:42", "klant@example.nl")
        sleutel = f"order_confirmation:ctx{eigen.pk}:retry2"
        self.assertTrue(is_retry_key_for(eigen, "order_confirmation", sleutel))
        self.assertFalse(is_retry_key_for(ander, "order_confirmation", sleutel))
        self.assertFalse(is_retry_key_for(eigen, "order_reminder", sleutel))
        self.assertFalse(is_retry_key_for(eigen, "order_confirmation", sleutel + "x"))
