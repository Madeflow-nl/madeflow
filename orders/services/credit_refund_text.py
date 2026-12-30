"""Wat de klant en de bakker over het geld van een creditfactuur lezen.

De creditmail, de mailcontext en de regel op het factuurdetail zeggen woord voor
woord hetzelfde als de badge. Zie ``docs/features/creditfactuur-terugstorten.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils import timezone

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import Invoice
from payments.models import Refund

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    Actor = AbstractBaseUser | AnonymousUser | None

logger = get_logger(__name__)


def mail_credit_note(credit_note: Invoice, *, actor: Actor = None) -> bool:
    """Verstuur de creditmail met PDF naar de klant ("Creditfactuur nu mailen").

    Contract: ``False`` zonder e-mailadres in de snapshot of als versturen mislukt
    (ook bij een exception: de creditfactuur bestaat dan al en blijft staan);
    ``True`` als de mail weg is (dan ook ``log_activity``). Zelfde verzendpad als
    de knop "Versturen" (``send_credit_note_email``).
    """
    from orders.services.invoice_email import send_credit_note_email

    if not (credit_note.recipient_snapshot or {}).get("email"):
        return False
    original = credit_note.credit_for
    correction_lines = [
        {
            "description": f"{item['product_name']} ({item['quantity']}x)",
            "amount": item["line_total"],
        }
        for item in (credit_note.line_items or [])
        if not item.get("is_shipping")
    ]
    try:
        sent = send_credit_note_email(
            credit_note, original.invoice_number if original else "", correction_lines
        )
    except Exception:
        # De creditfactuur bestaat al; een mailfout mag dat niet terugdraaien.
        logger.exception("credit_note_mail_failed", credit_note_id=credit_note.pk)
        return False
    if sent:
        log_activity(
            tenant=credit_note.tenant,
            actor=actor,
            action="invoice_sent",
            target_type="invoice",
            target_id=credit_note.pk,
            target_label=credit_note.invoice_number,
        )
    return sent


def credit_refund_mail_context(credit_note: Invoice) -> dict[str, Any]:
    """Wat de creditmail over het geld zegt; woord voor woord gelijk aan de badge.

    Contract: ``refund_via_mollie`` als er een refund aan de creditfactuur hangt
    (Mollie-route, ook als die nog wacht of opnieuw moet), anders maakt de bakker
    het over. ``original_open`` als de originele factuur nog niet betaald is: dan
    zegt de mail dat die gewoon volledig betaald wordt, zodat de klant niet zelf
    gaat aftrekken.
    """
    original = credit_note.credit_for
    return {
        "refund_via_mollie": Refund.objects.filter(credit_note=credit_note).exists(),
        "original_open": original is not None and not original.is_paid,
        "credit_amount_display": f"{abs(credit_note.total_incl_vat):.2f}".replace(".", ","),
    }


def credit_refund_detail(credit_note: Invoice) -> dict[str, Any]:
    """Wat het factuurdetail over de terugbetaling zegt en welke knoppen er horen.

    Contract: ``line`` is één zin in de taal van de mockup, ``actions`` een lijst
    uit ``terugbetaald`` / ``zelf_overgemaakt`` / ``opnieuw`` / ``verversen``. Leest
    alleen; geen Mollie-call.
    """
    status = credit_note.status
    amount = "€ " + credit_refund_mail_context(credit_note)["credit_amount_display"]
    refunds = sorted(credit_note.credit_refunds.all(), key=lambda r: (r.created_at, r.pk))
    latest = refunds[-1] if refunds else None
    if status == "refunded":
        return _detail_refunded(credit_note, amount, latest)
    if status == "refund_running" and latest is not None:
        return _detail_running(latest)
    if status == "refund_failed":
        return _detail_failed(amount, latest)
    return _detail_open(credit_note, amount)


def _day(moment: Any) -> str:
    from django.utils import dateformat

    return dateformat.format(timezone.localtime(moment), "j M").lower()


def _detail_refunded(credit_note: Invoice, amount: str, latest: Refund | None) -> dict[str, Any]:
    how = "via Mollie" if latest and latest.status == Refund.STATUS_REFUNDED else "zelf overgemaakt"
    moment = credit_note.refunded_at or (latest.updated_at if latest else timezone.now())
    return {"line": f"{amount} terugbetaald op {_day(moment)} ({how}).", "actions": []}


def _detail_running(latest: Refund) -> dict[str, Any]:
    if latest.metadata.get("waiting_for_active_refund"):
        line = "Wacht op een eerdere terugstorting op dezelfde betaling. U hoeft niets te doen."
    else:
        line = f"Via Mollie gestart op {_day(latest.created_at)}. U hoeft niets te doen."
    return {"line": line, "actions": ["verversen"]}


def _detail_failed(amount: str, latest: Refund | None) -> dict[str, Any]:
    error = str((latest.metadata if latest else {}).get("mollie_error", ""))
    line = f"Mollie kon {amount} niet terugstorten."
    if error:
        line += f" Melding van Mollie: {error}"
    return {"line": line, "actions": ["opnieuw", "zelf_overgemaakt"]}


def _detail_open(credit_note: Invoice, amount: str) -> dict[str, Any]:
    snapshot = credit_note.recipient_snapshot or {}
    name = snapshot.get("company") or snapshot.get("person") or "de klant"
    return {
        "line": f"Maak {amount} over naar {name}, onder vermelding van "
        f"{credit_note.invoice_number}.",
        "actions": ["terugbetaald"],
    }
