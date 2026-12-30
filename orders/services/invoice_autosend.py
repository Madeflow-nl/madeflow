"""Beslis-service: mag een factuur automatisch verstuurd worden?

Eén bron van waarheid voor de auto-verzend-beslissing, met een reden zodat de
surfacing (melding-per-run + Niet-verstuurd-tab + klantkaart-signalen) erop kan
leunen. Pure functies zonder DB-queries: invoice, account en tenant zijn al
geladen. Fail-closed: een ontbrekende vlag of leeg e-mailadres levert nooit
``OK`` op.

Pad B (verzamelfactuur-cron) gebruikt de volledige ``should_auto_send``; Pad A
(directe per-order factuur) gebruikt alleen ``has_billing_email`` (geen
toggle-gate; keuze 1 uit het plan). De callers worden in latere commits
aangesloten (COMMIT_3/4).
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from orders.models.invoice import Invoice


class SendDecision(StrEnum):
    OK = "ok"
    TENANT_OFF = "tenant_off"
    CUSTOMER_OFF = "customer_off"
    NO_EMAIL = "no_email"


def has_billing_email(invoice: Invoice) -> bool:
    """True als de bevroren factuur-snapshot een verzend-e-mailadres bevat.

    Spiegelt de e-mail-check in ``send_invoice_email`` exact: geeft dit False,
    dan bailt ``send_invoice_email`` bij stap 2 (return False). Het snapshot-
    e-mailadres is al gestript bij aanmaken (``_build_recipient_snapshot``).
    """
    snapshot = invoice.recipient_snapshot or {}
    return bool(snapshot.get("email", ""))


def should_auto_send(invoice: Invoice, account: CustomerAccount, tenant: Tenant) -> SendDecision:
    """Bepaal of de verzamelfactuur-cron deze factuur automatisch mag versturen.

    Precedentie (fail-closed): tenant-vlag uit -> ``TENANT_OFF``; anders
    per-klant-vlag uit -> ``CUSTOMER_OFF``; anders geen e-mailadres ->
    ``NO_EMAIL``; anders ``OK``. Alleen ``OK`` betekent: nu echt versturen. De
    tenant-vlag is de bovenste poort en wint ook als de klant-vlag uit staat of
    het e-mailadres ontbreekt.
    """
    if not tenant.auto_send_invoices:
        return SendDecision.TENANT_OFF
    if not account.auto_send_invoice:
        return SendDecision.CUSTOMER_OFF
    if not has_billing_email(invoice):
        return SendDecision.NO_EMAIL
    return SendDecision.OK
