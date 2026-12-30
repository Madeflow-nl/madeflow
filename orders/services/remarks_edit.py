"""
Service for editing order remarks.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.db import transaction

from core.logging import get_logger
from orders.models import Order

logger = get_logger(__name__)


class RemarksEditService:
    """Service for editing order remarks."""

    @transaction.atomic
    def update_remarks(
        self, order: Order, remarks: str, request_id: str | None = None
    ) -> dict[str, Any]:
        """
        Update order remarks.

        Args:
            order: Order instance
            remarks: Remarks text (will be trimmed, max 5000 chars)
            request_id: Optional request ID for idempotency (if None, generates one)

        Returns:
            Dict with success status
        """
        if not request_id:
            request_id = str(uuid.uuid4())

        # Trim and validate remarks
        remarks = remarks.strip() if remarks else ""
        # Max length: 5000 characters
        if len(remarks) > 5000:
            remarks = remarks[:5000]

        # Update order
        order.notes = remarks
        order.save(update_fields=["notes"])

        return {
            "success": True,
            "remarks": order.notes,
        }
