"""Duurzame communicatiecontext per bestaand mailevent en ontvanger (COMMIT_66).

Eén rij per (tenant, bestaande logische event-ID, ontvanger): de `idempotency_key` die de
mailqueue al per mailevent gebruikt is de identiteit; de taal is gegeven, geen sleutel.
De rij legt vóór verzending vast in welke taal en voor welke objecten (order, klant, vaste
bestelling, factuur, medewerker) deze mail bedoeld is, zodat queue, directe mail, provider-
metadata, dead-letter en bounce-heraanbod er later naar kunnen verwijzen (COMMIT_67 e.v.).
Na aanmaken onveranderlijk. `EmailDeliveryLog` blijft de webhooklog.
"""

from __future__ import annotations

from typing import Any

from django.db import models

from core.managers import TenantQuerySet

COMMUNICATION_LANGUAGES = ("nl", "en", "de", "fr")
CONTEXT_ID_KEYS = frozenset({"order_id", "customer_id", "schedule_id", "invoice_id", "staff_id"})


def normalize_recipient(email: str) -> str:
    """Ontvanger zoals de context hem kent: zonder buitenste witruimte, in kleine letters."""
    return (email or "").strip().lower()


class CommunicationContext(models.Model):
    """Taal en context van één logisch mailevent voor één ontvanger; onveranderlijk."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="communication_contexts"
    )
    event_key = models.CharField(max_length=255)
    recipient = models.CharField(max_length=254)
    language = models.CharField(
        max_length=2, choices=[(code, code) for code in COMMUNICATION_LANGUAGES]
    )
    context_ids = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "notifications"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "event_key", "recipient"],
                name="uniq_communication_context_event_recipient",
            ),
            models.CheckConstraint(
                condition=models.Q(language__in=COMMUNICATION_LANGUAGES),
                name="communication_context_language_supported",
            ),
            models.CheckConstraint(
                condition=~models.Q(event_key=""), name="communication_context_event_key_set"
            ),
            models.CheckConstraint(
                condition=~models.Q(recipient=""), name="communication_context_recipient_set"
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Alleen aanmaken; een bestaande context verandert nooit (fail-closed)."""
        if self.pk is not None and not self._state.adding:
            raise ValueError("Communicatiecontext is onveranderlijk.")
        self.recipient = normalize_recipient(self.recipient)
        unknown = set(self.context_ids or {}) - CONTEXT_ID_KEYS
        if unknown or not all(
            type(value) is int and value > 0 for value in (self.context_ids or {}).values()
        ):
            raise ValueError("Ongeldige context-IDs.")
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.event_key} → {self.recipient} [{self.language}]"
