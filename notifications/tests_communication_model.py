"""Duurzame communicatiecontext per bestaand mailevent en ontvanger (COMMIT_66)."""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from notifications.communication_models import CommunicationContext


class CommunicationContextModelTests(TwoTenantTestCase):
    def context(self, **changes: Any) -> CommunicationContext:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "event_key": "order_confirmation:41",
            "recipient": "Klant@Example.com ",
            "language": "fr",
            "context_ids": {"order_id": 41, "customer_id": 7},
        }
        values.update(changes)
        return CommunicationContext.objects.create(**values)

    def refused_by_database(self, **changes: Any) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.context(**changes)

    def test_unique_per_event_and_recipient_and_language_is_no_key(self) -> None:
        first = self.context()
        self.assertEqual(first.recipient, "klant@example.com")
        # Zelfde event en ontvanger, andere taal: geen tweede context.
        self.refused_by_database(language="de", recipient="klant@example.com")
        self.context(recipient="partner@example.com", language="nl")
        self.context(event_key="order_confirmation:42")
        self.assertEqual(CommunicationContext.objects.for_tenant(self.tenant).count(), 3)

    def test_other_tenant_has_its_own_contexts_and_never_sees_these(self) -> None:
        self.context()
        other = self.context(tenant=self.other_tenant, language="nl")
        self.assertFalse(
            CommunicationContext.objects.for_tenant(self.other_tenant)
            .filter(language="fr")
            .exists()
        )
        self.assertEqual(list(CommunicationContext.objects.for_tenant(self.other_tenant)), [other])

    def test_context_is_immutable_after_creation(self) -> None:
        context = self.context()
        context.language = "de"
        with self.assertRaises(ValueError):
            context.save()
        self.assertEqual(CommunicationContext.objects.get(pk=context.pk).language, "fr")

    def test_invalid_language_key_or_context_ids_are_refused(self) -> None:
        self.refused_by_database(language="es")
        self.refused_by_database(event_key="")
        self.refused_by_database(recipient="  ")
        for ids in ({"product_id": 1}, {"order_id": "41"}, {"order_id": 0}):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.context(event_key=f"x:{ids}", context_ids=ids)
        self.assertEqual(CommunicationContext.objects.count(), 0)
