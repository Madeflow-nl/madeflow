"""Tests voor de pre-send dead-letter-store (COMMIT_1).

De regel die elke test uitspreekt: een mail die nooit verstuurd is, landt als
precies één tenant-gescoopte rij; een dubbele capture maakt geen tweede rij; en
een ontbrekende tenant faalt expliciet zonder een halve rij achter te laten.
"""

from __future__ import annotations

from datetime import UTC, datetime

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from notifications.email_queue.dead_letter import record_failed_email
from notifications.models import FailedOutboundEmail
from notifications.services.dead_letter_resend import resend_block_reason

# Vaste, klok-onafhankelijke timestamp (determinisme-guardrail: geen live klok).
_RESOLVED_AT = datetime(2026, 6, 13, 9, 0, tzinfo=UTC)


class DeadLetterCaptureTests(MadeFlowTestCase):
    def test_capture_maakt_tenant_gescoopte_rij(self) -> None:
        row = record_failed_email(
            tenant_id=self.tenant.pk,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={"order_id": 42},
            idempotency_key="ready-for-pickup:42",
            failure_reason="MaxRetriesExceededError",
        )
        self.assertEqual(FailedOutboundEmail.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(row.tenant_id, self.tenant.pk)
        self.assertEqual(row.recipient, "klant@example.nl")
        self.assertIsNone(row.resolved_at)

    def test_for_tenant_scheidt_tenants(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-dl")
        record_failed_email(
            tenant_id=self.tenant.pk,
            mail_type="ready_for_pickup",
            recipient="a@example.nl",
            context_ids={},
            idempotency_key="key-a",
            failure_reason="render-fout",
        )
        record_failed_email(
            tenant_id=other.pk,
            mail_type="ready_for_pickup",
            recipient="b@example.nl",
            context_ids={},
            idempotency_key="key-b",
            failure_reason="render-fout",
        )
        mine = FailedOutboundEmail.objects.for_tenant(self.tenant)
        self.assertEqual(mine.count(), 1)
        self.assertEqual(mine.get().recipient, "a@example.nl")
        self.assertEqual(FailedOutboundEmail.objects.for_tenant(other).count(), 1)

    def test_dubbele_capture_zelfde_idempotency_key_geen_tweede_rij(self) -> None:
        first = record_failed_email(
            tenant_id=self.tenant.pk,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="ready-for-pickup:42",
            failure_reason="eerste fout",
        )
        second = record_failed_email(
            tenant_id=self.tenant.pk,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="ready-for-pickup:42",
            failure_reason="tweede fout",
        )
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(FailedOutboundEmail.objects.for_tenant(self.tenant).count(), 1)

    def test_ontbrekende_tenant_faalt_zonder_rij(self) -> None:
        with self.assertRaises(ValueError):
            record_failed_email(
                tenant_id=0,
                mail_type="ready_for_pickup",
                recipient="klant@example.nl",
                context_ids={},
                idempotency_key="key-x",
                failure_reason="render-fout",
            )
        self.assertEqual(FailedOutboundEmail.objects.for_tenant(self.tenant).count(), 0)

    def test_resolved_at_markeert_opgelost(self) -> None:
        row = record_failed_email(
            tenant_id=self.tenant.pk,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="ready-for-pickup:42",
            failure_reason="render-fout",
        )
        row.resolved_at = _RESOLVED_AT
        row.save(update_fields=["resolved_at"])

        reloaded = FailedOutboundEmail.objects.for_tenant(self.tenant).get(pk=row.pk)
        self.assertEqual(reloaded.resolved_at, _RESOLVED_AT)
        # Opgelost = gemarkeerd, niet verwijderd: de rij blijft bestaan.
        self.assertEqual(FailedOutboundEmail.objects.for_tenant(self.tenant).count(), 1)


class DeadLetterHeropentBijNieuweMislukkingTests(MadeFlowTestCase):
    """Een mail die opnieuw strandt moet herstelbaar blijven.

    `resolved_at` wordt gezet zodra een resend de mail opnieuw *aanbiedt*, niet
    zodra hij bezorgd is. Faalt die poging alsnog, dan moet de capture de rij
    heropenen; anders sluit de rij zichzelf af op het moment dat hij juist faalt
    en is er geen weg terug (de unieke `idempotency_key` verhindert een tweede
    rij, en de resolved-check verhindert de knop).
    """

    def _capture(self, reason: str) -> FailedOutboundEmail:
        return record_failed_email(
            tenant_id=self.tenant.pk,
            mail_type="order_confirmation",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="order-confirmation:1",
            failure_reason=reason,
        )

    def test_eerste_mislukking_telt_als_een_poging(self) -> None:
        row = self._capture("eerste fout")
        self.assertEqual(row.attempts, 1)
        self.assertIsNone(row.resolved_at)

    def test_herhaalde_mislukking_wist_resolved_at(self) -> None:
        row = self._capture("eerste fout")
        row.resolved_at = _RESOLVED_AT
        row.save(update_fields=["resolved_at"])

        opnieuw = self._capture("tweede fout")

        self.assertEqual(opnieuw.pk, row.pk)
        self.assertIsNone(opnieuw.resolved_at)
        self.assertEqual(FailedOutboundEmail.objects.for_tenant(self.tenant).count(), 1)

    def test_herhaalde_mislukking_telt_op_en_bewaart_nieuwste_reden(self) -> None:
        self._capture("eerste fout")
        opnieuw = self._capture("tweede fout")

        self.assertEqual(opnieuw.attempts, 2)
        self.assertEqual(opnieuw.failure_reason, "tweede fout")

    def test_rij_blijft_herstelbaar_na_mislukte_resend(self) -> None:
        """Regressie: op 3 sep 2026 bleef een bevestiging onherstelbaar hangen.

        De resend zette `resolved_at`, het renderen faalde opnieuw, en daarna
        weigerde de knop met "Deze mail is al opgelost."
        """
        row = self._capture("Missing staticfiles manifest entry")
        # Wat resend_dead_letter doet: aanbieden en de rij als opgelost markeren.
        row.resolved_at = _RESOLVED_AT
        row.save(update_fields=["resolved_at"])
        self.assertIsNotNone(resend_block_reason(row))

        # De aangeboden mail strandt opnieuw.
        opnieuw = self._capture("Missing staticfiles manifest entry")

        self.assertIsNone(resend_block_reason(opnieuw))
