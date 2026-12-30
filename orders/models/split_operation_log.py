"""SplitOperationLog: audit-log per order-split operatie."""

from __future__ import annotations

import traceback
import uuid

from django.db import models
from django.utils.translation import pgettext_lazy


class SplitOperationLog(models.Model):
    """
    Logs every split operation for observability and debugging.

    Tracks the full lifecycle of a split operation from start to completion,
    including any errors that occur during the process.

    ``response_summary_json`` shape (set door :pymeth:`OrderSplitService.execute_split`)::

        {
            "child_count": int,
            "children": [{"id": int}, ...],
            "mail_status": {
                "<child_id>": "sent" | "failed"
                              | "skipped_recurring" | "skipped_counter",
                ...
            },
        }

    ``mail_status`` documenteert per child of de bevestigingsmail is verstuurd
    of waarom hij is overgeslagen. Geen schema-change: JSONField shape-extensie.
    """

    STATUS_CHOICES = [
        ("STARTED", pgettext_lazy("splitlog", "Started")),
        ("COMPLETED", pgettext_lazy("splitlog", "Completed")),
        ("SUCCESS_WITH_WARNINGS", pgettext_lazy("splitlog", "Success with Warnings")),
        ("FAILED", pgettext_lazy("splitlog", "Failed")),
    ]

    operation_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        help_text="Unique identifier for this split operation",
    )
    parent_order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="split_operation_logs",
        help_text="Parent order that was split",
    )
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="User who initiated the split",
    )
    created_at = models.DateTimeField(
        auto_now_add=True, db_index=True, help_text="When the split operation started"
    )
    status = models.CharField(
        max_length=25,  # Increased to fit 'SUCCESS_WITH_WARNINGS' (21 chars)
        choices=STATUS_CHOICES,
        default="STARTED",
        db_index=True,
        help_text="Current status of the split operation",
    )
    request_payload_json = models.JSONField(
        null=True, blank=True, help_text="Request payload (allocations + pickup_dates)"
    )
    response_summary_json = models.JSONField(
        null=True, blank=True, help_text="Response summary (child order ids + woo ids)"
    )
    error_message = models.TextField(
        blank=True, help_text="Short error message if operation failed"
    )
    error_trace_snippet = models.TextField(
        blank=True, max_length=2000, help_text="Error traceback snippet (max 2000 chars)"
    )

    class Meta:
        app_label = "orders"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["parent_order", "-created_at"]),
            models.Index(fields=["status", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"Split {self.operation_id} - {self.parent_order} - {self.status}"

    def set_error(self, error: Exception, max_trace_length: int = 2000) -> None:
        """Helper to set error message and traceback snippet."""
        self.error_message = str(error)[:500]  # Limit error message
        trace_str = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        self.error_trace_snippet = trace_str[:max_trace_length]
        self.status = "FAILED"

    @property
    def mail_status_summary(self) -> dict[str, list[str]]:
        """Parse ``response_summary_json['mail_status']`` naar drie buckets.

        Retourneert ``{"sent": [...], "failed": [...], "skipped": [...]}`` met
        de child-``order_number`` waarden. Recurring- en counter-skips vallen
        beide onder ``skipped`` (de UI-laag toont één samengevoegde bucket;
        de detail-reden staat los in ``response_summary_json``). Defensief:
        ontbrekend of leeg ``response_summary_json`` geeft lege buckets, geen
        exception — zodat een log uit een failed-status nog steeds leesbaar is.
        """
        summary: dict[str, list[str]] = {"sent": [], "failed": [], "skipped": []}
        payload = self.response_summary_json or {}
        mail_status = payload.get("mail_status") if isinstance(payload, dict) else None
        if not isinstance(mail_status, dict):
            return summary
        for order_number, status in mail_status.items():
            if status == "sent":
                summary["sent"].append(str(order_number))
            elif status == "failed":
                summary["failed"].append(str(order_number))
            elif status in ("skipped_recurring", "skipped_counter", "skipped"):
                summary["skipped"].append(str(order_number))
        return summary
