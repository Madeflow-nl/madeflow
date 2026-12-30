"""Bonnen van een pinbetaling bewaren en terugvinden (CCV_8).

De stekker geeft door wat de aanbieder bij een einduitspraak teruggaf; deze dienst bewaart
het één keer per betaling. Bewaren mag het lezen van een uitkomst nooit breken: geld gaat
voor de bon. De bontekst komt in geen log.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.logging import get_logger
from payments.models import Payment, PinReceipt

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

KIND_CUSTOMER = "customer"
KIND_MERCHANT = "merchant"
KIND_JOURNAL = "journal"
RECEIPT_KINDS = (KIND_CUSTOMER, KIND_MERCHANT, KIND_JOURNAL)
# Eerste regel van een herdruk. Vast woord op de bon, in elke taal hetzelfde.
DUPLICATE_MARK = "DUPLICAAT"
_POS_METHOD = "pointofsale"


@dataclass(frozen=True)
class ReceiptData:
    """Wat een aanbieder bij de uitkomst teruggaf. ``repr`` toont bewust geen tekst."""

    customer_receipt: str = ""
    merchant_receipt: str = ""
    journal_receipt: str = ""
    e_journal: str = ""
    print_customer_receipt: bool = False
    ask_customer_identification: bool = False
    ask_customer_signature: bool = False
    ask_merchant_signature: bool = False

    def __repr__(self) -> str:
        return "ReceiptData(...)"

    @property
    def has_text(self) -> bool:
        return bool(
            self.customer_receipt or self.merchant_receipt or self.journal_receipt or self.e_journal
        )


def store_pin_receipt(
    *, tenant: Tenant, payment: Payment, provider: str, reference: str, data: ReceiptData
) -> None:
    """Bewaar de bon bij deze betaling; een tweede keer doet niets (één insert, geen lezing vooraf)."""
    # audit: geen gebruikersactie - de bon volgt uit de uitspraak van de aanbieder
    if not data.has_text:
        return
    try:
        PinReceipt.objects.bulk_create(
            [
                PinReceipt(
                    tenant=tenant,
                    payment_id=payment.pk,
                    provider=provider,
                    provider_reference=reference,
                    terminal_id=str((payment.metadata or {}).get("terminal_id") or ""),
                    customer_receipt=data.customer_receipt,
                    merchant_receipt=data.merchant_receipt,
                    journal_receipt=data.journal_receipt,
                    e_journal=data.e_journal,
                    print_customer_receipt=data.print_customer_receipt,
                    ask_customer_identification=data.ask_customer_identification,
                    ask_customer_signature=data.ask_customer_signature,
                    ask_merchant_signature=data.ask_merchant_signature,
                )
            ],
            ignore_conflicts=True,
        )
    except Exception:  # noqa: BLE001 - geld gaat voor de bon; zonder de tekst in het log
        logger.error("pin_receipt_store_failed", payment_id=payment.pk, provider=provider)


def receipt_for_payment(tenant: Tenant, payment_id: int) -> PinReceipt | None:
    """De bon van deze betaling, alleen binnen de eigen bakkerij."""
    bon: PinReceipt | None = (
        PinReceipt.objects.for_tenant(tenant).filter(payment_id=payment_id).first()
    )
    return bon


def latest_receipt_for_terminal(tenant: Tenant, terminal_id: str) -> PinReceipt | None:
    """De laatste bon die op deze terminal is gemaakt, alleen binnen de eigen bakkerij."""
    if not terminal_id:
        return None
    bon: PinReceipt | None = (
        PinReceipt.objects.for_tenant(tenant)
        .filter(terminal_id=terminal_id)
        .order_by("-created_at", "-pk")
        .first()
    )
    return bon


def receipt_of_last_pin(tenant: Tenant, terminal_id: str) -> PinReceipt | None:
    """De bon van de LAATSTE pin op deze terminal, of niets als die er geen heeft.

    Bewust niet "de laatste bon": na een afgebroken of nog lopende pin is er geen bon, en dan
    mag de kassa niet de bon van de vorige klant tonen.
    """
    if not terminal_id:
        return None
    laatste = (
        Payment.objects.filter(
            order__tenant=tenant, method=_POS_METHOD, metadata__terminal_id=terminal_id
        )
        .order_by("-created_at", "-pk")
        .values_list("pk", flat=True)
        .first()
    )
    if laatste is None:
        return None
    return receipt_for_payment(tenant, laatste)


def receipt_text(receipt: PinReceipt, kind: str, *, duplicate: bool = False) -> str:
    """De tekst van één soort bon; een herdruk krijgt het duplicaatwoord op regel 1.

    De bewaarde bon wijzigt niet: het woord komt alleen in wat hier teruggaat. Een soort
    die deze bon niet heeft geeft een lege tekst, ook bij een herdruk.
    """
    text = {
        KIND_CUSTOMER: receipt.customer_receipt,
        KIND_MERCHANT: receipt.merchant_receipt,
        KIND_JOURNAL: receipt.journal_receipt,
    }.get(kind, "")
    if not text:
        return ""
    return f"{DUPLICATE_MARK}\n{text}" if duplicate else text


def pin_questions(receipt: PinReceipt | None) -> dict[str, object] | None:
    """Wat de kassier van de aanbieder moet controleren, of niets.

    ``key`` is stabiel per betaling, zodat de kassa de vraag één keer toont.
    """
    if receipt is None:
        return None
    if not (
        receipt.ask_customer_identification
        or receipt.ask_customer_signature
        or receipt.ask_merchant_signature
    ):
        return None
    return {
        "key": str(receipt.payment_id),
        "identification": receipt.ask_customer_identification,
        "customer_signature": receipt.ask_customer_signature,
        "merchant_signature": receipt.ask_merchant_signature,
    }
