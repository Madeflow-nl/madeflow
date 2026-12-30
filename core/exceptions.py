"""
Custom exceptions for bakery backoffice.

Error hierarchy:
- BakeryError (base)
  - PDFGenerationError (PDF creation failures)
  - ServiceError (business logic errors)
    - OrderSplitError (order split failures)
    - RemarksUpdateError (remarks update failures)
    - ProductionError (production planning failures)
    - InvoiceError (invoice failures)
      - InvoiceValidationError (missing data)
      - InvoiceNumberError (counter race condition)
      - InvoicePDFError (PDF generation/storage)
"""

from __future__ import annotations

from typing import Any


class BakeryError(Exception):
    """Base exception for all bakery backoffice errors."""

    def __init__(self, message: str, details: dict[str, Any] | None = None):
        self.message = message
        self.details = details or {}
        super().__init__(message)

    def __str__(self) -> str:
        if self.details:
            return f"{self.message} (details: {self.details})"
        return self.message


# === PDF Errors ===


class PDFGenerationError(BakeryError):
    """PDF generation failed."""

    def __init__(
        self,
        message: str,
        order_id: int | None = None,
        order_ids: list[int] | None = None,
        details: dict[str, Any] | None = None,
    ):
        self.order_id = order_id
        self.order_ids = order_ids

        enriched_details = details or {}
        if order_id:
            enriched_details["order_id"] = order_id
        if order_ids:
            enriched_details["order_ids"] = order_ids
            enriched_details["batch_size"] = len(order_ids)

        super().__init__(message, enriched_details)


# === Service Errors ===


class ServiceError(BakeryError):
    """Business logic error in service layer."""

    pass


class OrderSplitError(ServiceError):
    """Order split operation failed."""

    def __init__(
        self,
        message: str,
        order_id: int | None = None,
        child_count: int | None = None,
        details: dict[str, Any] | None = None,
    ):
        self.order_id = order_id
        self.child_count = child_count

        enriched_details = details or {}
        if order_id:
            enriched_details["order_id"] = order_id
        if child_count:
            enriched_details["child_count"] = child_count

        super().__init__(message, enriched_details)


class RemarksUpdateError(ServiceError):
    """Remarks update operation failed."""

    def __init__(
        self, message: str, order_id: int | None = None, details: dict[str, Any] | None = None
    ):
        self.order_id = order_id

        enriched_details = details or {}
        if order_id:
            enriched_details["order_id"] = order_id

        super().__init__(message, enriched_details)


class ProductionError(ServiceError):
    """Productie-gerelateerde fout."""

    pass


class InvoiceError(ServiceError):
    """Factuur-gerelateerde fout."""

    def __init__(
        self,
        message: str,
        invoice_number: str | None = None,
        order_id: int | None = None,
        order_ids: list[int] | None = None,
        details: dict[str, Any] | None = None,
    ):
        self.invoice_number = invoice_number
        self.order_id = order_id
        self.order_ids = order_ids

        enriched_details = details or {}
        if invoice_number:
            enriched_details["invoice_number"] = invoice_number
        if order_id:
            enriched_details["order_id"] = order_id
        if order_ids:
            enriched_details["order_ids"] = order_ids

        super().__init__(message, enriched_details)


class InvoiceValidationError(InvoiceError):
    """Validatie gefaald bij factuur-aanmaak (ontbrekende data)."""

    pass


class InvoiceNumberError(InvoiceError):
    """Factuurnummer generatie gefaald (counter race condition)."""

    pass


class InvoicePDFError(InvoiceError):
    """PDF generatie of opslag gefaald."""

    pass


class AccountingSyncError(ServiceError):
    """Fout bij synchronisatie met extern boekhoudpakket.

    Optioneel ``status_code``: de HTTP-status van de provider-call die faalde,
    zodat de connect-view een specifieke ``error_key`` (en passende copy) kan
    teruggeven (401 = sleutel fout, 403 = geen API-toegang, 5xx = onbereikbaar).
    """

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
        *,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message, details)
        self.status_code = status_code


class AccountingConnectionError(AccountingSyncError):
    """Het pakket weigert de sleutel of login: er is niets verstuurd en opnieuw koppelen helpt.

    Telt niet als poging van de factuur, dagomzet of betaling die toevallig aan de beurt was.
    """
