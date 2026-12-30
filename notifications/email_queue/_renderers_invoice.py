"""Factuurmails voor de queue; bestaande opgeslagen PDF en tenantgrens behouden."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from notifications.email_queue.tasks import EmailAttachment


def render_invoice_send(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str, EmailAttachment]:
    """Render de factuurmail + PDF-bijlage voor de queue (cron-pad).

    Hergebruikt de directe-send-helpers (`_build_invoice_email_context`,
    `_get_from_email`, dezelfde templates) - geen tweede implementatie. De PDF wordt
    NIET hier gegenereerd (mail-worker heeft alleen :ro media): hij is door het cron-pad
    (COMMIT_08) gepersisteerd op `invoice.pdf_file`. Ontbreekt hij, dan faalt de renderer
    fail-closed (dead-letter) i.p.v. een mail zonder bijlage de deur uit te sturen. De
    Mollie-betaallink komt uit de reeds opgeslagen `invoice.payment_link_url` (geen
    Mollie-call in de worker). Tenant-gescopet: een invoice van een andere tenant wordt
    niet gevonden -> dead-letter i.p.v. lek.
    """
    from django.template.loader import render_to_string

    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email
    from orders.models import Invoice
    from orders.services.invoice_email import _build_invoice_email_context, factuur_onderwerp

    invoice_id = context_ids.get("invoice_id")
    if invoice_id is None:
        raise MailgunPermanent("invoice_send renderer needs context_ids['invoice_id']")

    invoice = (
        Invoice.objects.filter(pk=invoice_id, tenant_id=tenant_id).select_related("tenant").first()
    )
    if invoice is None:
        raise MailgunPermanent(
            f"invoice_send: invoice {invoice_id} not found for tenant {tenant_id}"
        )

    if not invoice.pdf_file:
        raise MailgunPermanent(
            f"invoice_send: invoice {invoice.invoice_number} heeft geen gepersisteerde PDF"
        )

    tenant = invoice.tenant
    subject = factuur_onderwerp(invoice)
    from payments.services_direct_debit import invoice_will_be_debited

    ctx = _build_invoice_email_context(invoice, invoice.payment_link_url or None)
    ctx["subject"] = subject
    # Vooraankondiging in plaats van een knop: de incasso-beslisregel is dezelfde
    # als die van de afschrijving zelf, dus de mail belooft nooit iets anders.
    ctx["direct_debit_notice"] = invoice_will_be_debited(invoice)
    html_body = render_to_string("emails/invoice_email.html", ctx)
    plain_body = render_to_string("emails/invoice_email.txt", ctx)
    from_email = _get_from_email(tenant)

    invoice.pdf_file.open("rb")
    pdf_content = invoice.pdf_file.read()
    invoice.pdf_file.close()
    # Schone, leesbare bijlage-naam (niet de onraadbare media-filename); de
    # mail-worker-task hangt 'm via msg.attach(...).
    attachment = (f"factuur-{invoice.invoice_number}.pdf", pdf_content, "application/pdf")

    return subject, html_body, plain_body, from_email, attachment


def render_invoice_reminder(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render een betalingsherinnering of aanmaning voor de queue.

    Eén renderer voor alle drie de treden; `context_ids["reminder_stage"]` (1, 2
    of 3) kiest onderwerp en tekst. Geen PDF-bijlage: de factuur zelf is al
    verstuurd, deze mail verwijst er alleen naar (betaallink + betaalgegevens).

    `days_overdue` wordt hier berekend, op verzendmoment, zodat een mail die een
    dag in de queue heeft gestaan het juiste aantal dagen noemt. Tenant-gescopet:
    een invoice van een andere tenant wordt niet gevonden -> dead-letter i.p.v. lek.
    """
    from django.template.loader import render_to_string
    from django.utils import timezone

    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email
    from orders.models import Invoice
    from orders.services.invoice_email import _build_invoice_email_context
    from orders.services.invoice_reminders import REMINDER_SUBJECTS, reminder_subject

    invoice_id = context_ids.get("invoice_id")
    if invoice_id is None:
        raise MailgunPermanent("invoice_reminder renderer needs context_ids['invoice_id']")

    stage = context_ids.get("reminder_stage")
    if stage not in REMINDER_SUBJECTS:
        raise MailgunPermanent(f"invoice_reminder: onbekende trede {stage!r}")

    invoice = (
        Invoice.objects.filter(pk=invoice_id, tenant_id=tenant_id).select_related("tenant").first()
    )
    if invoice is None:
        raise MailgunPermanent(
            f"invoice_reminder: invoice {invoice_id} not found for tenant {tenant_id}"
        )

    # Alle drie de treden in de mailtaal (76T013; de aanmaning sinds 76T022, besluit productowner
    # 2026-11-18): onderwerp, zinnen, datums en labels in één taal per mail.
    subject = reminder_subject(invoice, stage)
    ctx = _build_invoice_email_context(invoice, invoice.payment_link_url or None)
    ctx["subject"] = subject
    ctx["reminder_stage"] = stage
    ctx["days_overdue"] = str(max((timezone.localdate() - invoice.due_date).days, 0))
    html_body = render_to_string("emails/invoice_reminder.html", ctx)
    plain_body = render_to_string("emails/invoice_reminder.txt", ctx)
    from_email = _get_from_email(invoice.tenant)

    return subject, html_body, plain_body, from_email
