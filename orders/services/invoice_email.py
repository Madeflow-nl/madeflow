"""Invoice email service: payment links, sending, reminders."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext

from core.language_dates import taaldatum
from core.logging import get_logger
from core.services.host_urls import host_url
from notifications.mail_routing import apply_routing
from notifications.services import _get_from_email
from notifications.services.provider import connection_for
from orders.services.factuur_saldo import factuur_saldo
from orders.services.invoice_pdf_naming import make_pdf_filename

if TYPE_CHECKING:
    from orders.models import Invoice

logger = get_logger(__name__)


def _set_tracking_metadata(
    msg: EmailMultiAlternatives,
    invoice: Invoice,
    email_type: str,
    context: Any = None,
) -> None:
    """Zet provider-agnostische tracking-metadata + tag.

    Anymail vertaalt ``msg.metadata`` naar provider-eigen custom data; bij Mailgun
    komt het terug als user-variables waarop de webhook een EmailDeliveryLog mapt.
    """
    from orders.services.factuur_orders import factuur_orders

    eerste = factuur_orders(invoice)
    order = eerste[0] if eerste else None
    msg.metadata = {  # type: ignore[attr-defined]
        "tenant_id": str(invoice.tenant_id),
        "email_type": email_type,
        "order_id": str(order.pk) if order else "",
        "invoice_id": str(invoice.pk),
    }
    if context is not None:
        from notifications.provider_metadata import CONTEXT_REF_FIELD

        # Zelfde koppeling als de queue (COMMIT_70): de webhook vindt zo de context terug.
        # De korte veldnaam: Postmark weigert een naam boven de 20 tekens met HTTP 422.
        msg.metadata[CONTEXT_REF_FIELD] = str(context.pk)  # type: ignore[attr-defined]
    msg.tags = [email_type] if email_type else []  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Mollie Payment Link
# ---------------------------------------------------------------------------

# (connect, read) timeout in seconden voor de Mollie-call. Expliciet en bewust
# bounded zodat één hangende externe call de 06:00-verzamelfactuur-run niet
# stalt. De Mollie-client retry't intern 3x (lib-default), dus de worst-case is
# ~ (5+15)*3 ≈ 60s — daarna faalt deze functie soft (return None) en gaat de
# factuurmail alsnog uit zonder betaallink.
MOLLIE_PAYMENT_TIMEOUT = (5, 15)


def create_invoice_payment_link(invoice: Invoice) -> str | None:
    """Create a Mollie payment link for the invoice.

    Returns the payment link URL, or None if Mollie is not configured
    or the API call fails. Idempotent: returns existing URL if already set.

    De key komt uitsluitend uit ``invoice.tenant``; nooit een terugval op
    ``settings.MOLLIE_API_KEY`` (dan zou het geld op het platformaccount landen).

    De Mollie-client krijgt een expliciete ``MOLLIE_PAYMENT_TIMEOUT`` mee
    (connect/read), fail-closed-bounded; bij een timeout of andere fout faalt
    deze functie soft (``None``) en blijft de verzend-lus doorlopen.
    """
    if invoice.payment_link_url:
        return invoice.payment_link_url
    # Het object kan verouderd zijn: ``_plan_betaallink`` maakt de link na de commit op een
    # vers object, en de factuurrun stuurt daarna het oude object door naar de mail. Zonder
    # deze herlezing kwam er een tweede Mollie-link (21 dec 2026, KRS-2026-0189).
    if invoice.pk:
        vers = (
            type(invoice)
            .objects.filter(pk=invoice.pk)
            .values("payment_link_url", "mollie_payment_link_id")
            .first()
        )
        if vers and vers["payment_link_url"]:
            invoice.payment_link_url = vers["payment_link_url"]
            invoice.mollie_payment_link_id = vers["mollie_payment_link_id"]
            return invoice.payment_link_url

    from payments.language import ProviderLocaleError, mollie_locale_fields

    try:
        # Payment links kennen geen `locale` (COMMIT_79/81); de factuurtaal wordt wel
        # getoetst. Onze eigen betaalpagina (`invoice_pay`) volgt de factuurtaal.
        taalvelden = mollie_locale_fields("payment_links", invoice.language)
    except ProviderLocaleError:
        logger.warning(
            "invoice_payment_link_language", extra={"invoice_number": invoice.invoice_number}
        )
        return None

    tenant = invoice.tenant

    # Check for Mollie API key
    api_key = getattr(tenant, "mollie_api_key", "") or ""
    if not api_key:
        logger.info(
            "invoice_no_mollie_key",
            extra={"invoice_number": invoice.invoice_number},
        )
        return None

    try:
        from mollie.api.client import Client as MollieClient

        client = MollieClient(timeout=MOLLIE_PAYMENT_TIMEOUT)
        client.set_api_key(api_key)

        # Build URLs op de tenant-eigen shop-host. De Mollie-webhook MOET op de host
        # van deze tenant binnenkomen; settings.SITE_URL is een globale platform-waarde
        # (ooit op een inmiddels verdwenen tenant gezet) en liet de webhook op een dode
        # host landen, waardoor betaallink-betalingen nooit als betaald werden
        # geregistreerd. SITE_URL blijft enkel de fallback voor tenants zonder eigen
        # (geverifieerd) domein.
        shop_domain = tenant.get_shop_domain() if tenant.domain else ""
        webhook_base = host_url(shop_domain) if shop_domain else settings.SITE_URL.rstrip("/")
        webhook_url = f"{webhook_base}/api/payments/invoice-webhook/"
        redirect_url = f"{host_url(shop_domain)}/" if shop_domain else settings.SITE_URL

        payment_link = client.payment_links.create(
            {
                "amount": {
                    "currency": "EUR",
                    # Deels betaald aan de kassa: de link vraagt alleen de rest.
                    "value": f"{factuur_saldo(invoice).te_betalen:.2f}",
                },
                "description": f"Factuur {invoice.invoice_number}",
                "redirectUrl": redirect_url,
                "webhookUrl": webhook_url,
                **taalvelden,
            }
        )

        invoice.mollie_payment_link_id = payment_link["id"]
        invoice.payment_link_url = payment_link["_links"]["paymentLink"]["href"]
        invoice.save(update_fields=["mollie_payment_link_id", "payment_link_url", "updated_at"])

        logger.info(
            "invoice_payment_link_created",
            extra={
                "invoice_number": invoice.invoice_number,
                "payment_link_id": payment_link["id"],
            },
        )
        return invoice.payment_link_url

    except Exception:
        logger.exception(
            "invoice_payment_link_failed",
            extra={"invoice_number": invoice.invoice_number},
        )
        return None


# ---------------------------------------------------------------------------
# Email context
# ---------------------------------------------------------------------------


def factuur_onderwerp(invoice: Invoice) -> str:
    """Onderwerp van de factuurmail in de actieve (mail)taal (76T008); bakkerijnaam letterlijk."""
    return gettext("Factuur %(nummer)s - %(bakkerij)s") % {
        "nummer": invoice.invoice_number,
        "bakkerij": invoice.tenant.name,
    }


def creditfactuur_onderwerp(invoice: Invoice) -> str:
    """Onderwerp van de creditmail in de actieve (mail)taal (76T010); bakkerijnaam letterlijk."""
    return gettext("Creditfactuur %(nummer)s - %(bakkerij)s") % {
        "nummer": invoice.invoice_number,
        "bakkerij": invoice.tenant.name,
    }


def _build_invoice_email_context(
    invoice: Invoice,
    payment_url: str | None = None,
) -> dict[str, Any]:
    """Build context for invoice email templates.

    ``pay_button_url`` is de bestemming van de "Betaal direct"-knop: bij een
    bakker die bitcoin aan heeft staan de eigen betaalpagina (waar de klant
    tussen iDEAL en bitcoin kiest), anders de Mollie-betaallink zoals altijd.
    De keuze leunt op ``bitcoin_configured`` (databasevelden) en niet op de
    volledige gate met node-ping: deze functie draait ook in de mail-worker, die
    geen externe calls mag doen. Ligt de node plat, dan valt de bitcoin-knop op
    de betaalpagina zelf weg en blijft de Mollie-route staan; de link is dus
    nooit dood.
    """
    from branding.models import BrandKit
    from notifications.context import build_email_context
    from orders.services.invoice_pay_page import (
        build_invoice_pay_url,
        invoice_pay_page_available,
    )
    from pricing.services import bitcoin_configured

    tenant = invoice.tenant
    brandkit = BrandKit.load(tenant)
    snapshot = invoice.recipient_snapshot or {}

    # Build base K5 context — needs an order, use first linked order or create minimal
    from orders.services.factuur_orders import factuur_orders

    orders = factuur_orders(invoice)
    if orders:
        base_ctx = build_email_context(orders[0], tenant, brandkit)
    else:
        # Minimal context without order — build K5 tokens directly
        base_ctx = _build_brand_context_without_order(tenant, brandkit)

    company = snapshot.get("company", "")
    person = snapshot.get("person", "")
    klantnaam = company or person or "klant"

    pay_button_url = payment_url or ""
    if bitcoin_configured(tenant) and invoice_pay_page_available(invoice):
        pay_button_url = build_invoice_pay_url(invoice)

    base_ctx.update(
        {
            "klantnaam": klantnaam,
            "klant_zonder_naam": not (company or person),  # "Beste klant," (76T008)
            "invoice_number": invoice.invoice_number,
            "total_incl_vat": f"{invoice.total_incl_vat:.2f}",
            # DE "8. Oktober 2026" (76T018); NL, EN en FR ongewijzigd.
            "invoice_date": taaldatum(invoice.invoice_date, "j F Y"),
            "due_date": taaldatum(invoice.due_date, "j F Y"),
            "is_paid": invoice.is_paid,
            # Deels betaald: de mails noemen ook het betaalde deel en de rest.
            **_mail_saldo(invoice),
            "payment_link_url": payment_url or "",
            "pay_button_url": pay_button_url,
            "bank_iban": tenant.iban or "",
            "bank_account_name": tenant.bank_account_name or "",
            "tenant": tenant,
        }
    )
    return base_ctx


def _mail_saldo(invoice: Invoice) -> dict[str, str]:
    saldo = factuur_saldo(invoice)
    if not saldo.deels_betaald:
        return {}
    return {"al_betaald": f"{saldo.al_betaald:.2f}", "te_betalen": f"{saldo.te_betalen:.2f}"}


def _build_brand_context_without_order(
    tenant: Any,
    brandkit: Any,
) -> dict[str, Any]:
    """Build K5 email context when no order is available."""
    from branding.services import get_color_tokens, get_email_fonts
    from notifications.context import tint_color

    colors = get_color_tokens(tenant)
    email_fonts = get_email_fonts(brandkit.font_preset or "")

    success_tint = tint_color(colors["success"], 0.15)
    warning_tint = tint_color(colors["warning"], 0.15)
    danger_tint = tint_color(colors["danger"], 0.15)

    shop_domain = tenant.get_shop_domain() if tenant.domain else ""
    logo_url = ""
    if brandkit.logo:
        logo_url = brandkit.logo.url
        if logo_url.startswith("/") and shop_domain:
            logo_url = f"{host_url(shop_domain)}{logo_url}"

    return {
        "accent": colors["accent"],
        "accent_light": colors["accent_light"],
        "bg": colors["background"],
        "bg_light": colors["background_light"],
        "bg_dark": colors["background_dark"],
        "text": colors["text"],
        "text_light": colors["text_light"],
        "text_accent": colors["text_accent"],
        "button": colors["button"],
        "button_hover": colors["button_hover"],
        "button_text": colors["text_button"],
        "border": colors["border"],
        "border_light": colors["border_light"],
        "success": colors["success"],
        "warning": colors["warning"],
        "danger": colors["danger"],
        "success_tint": success_tint,
        "warning_tint": warning_tint,
        "danger_tint": danger_tint,
        "font_heading": email_fonts["heading"],
        "font_heading_style": email_fonts["heading_style"],
        "font_body": email_fonts["body"],
        "google_fonts_import_url": "",
        "bakkerij_naam": tenant.name,
        "tenant_address": tenant.company_address or "",
        "tenant_city": tenant.company_city or "",
        "contact_email": tenant.notification_email or "",
        "contact_phone": tenant.company_phone or "",
        "logo_url": logo_url,
        "webshop_url": host_url(shop_domain) if shop_domain else "",
        "current_year": timezone.now().year,
    }


# ---------------------------------------------------------------------------
# Send functions
# ---------------------------------------------------------------------------


def _ensure_pdf(invoice: Invoice) -> None:
    """Ensure invoice has a PDF file, generate if missing."""
    if invoice.has_pdf:
        return

    from orders.services.invoice_pdf_render import render_invoice_pdf

    # Nieuwe render in de opgeslagen documenttaal (COMMIT_65); een bestaand bestand blijft.
    pdf_bytes = render_invoice_pdf(invoice)

    from django.core.files.base import ContentFile

    filename = make_pdf_filename(invoice.invoice_number)
    invoice.pdf_file.save(filename, ContentFile(pdf_bytes), save=False)
    invoice.pdf_generated_at = timezone.now()
    invoice.save(update_fields=["pdf_file", "pdf_generated_at", "updated_at"])


def send_invoice_email(invoice: Invoice) -> bool:
    """Send invoice email with PDF attachment and optional payment link.

    Returns True if email was sent successfully.

    Timeouts: de Mollie-betaallink is bounded via ``MOLLIE_PAYMENT_TIMEOUT``; de
    e-mailverzending zelf loopt via de anymail/Mailgun HTTP-backend, die per
    request een timeout afdwingt (``ANYMAIL["REQUESTS_TIMEOUT"]``, default 30s —
    ruim genoeg voor de PDF-bijlage, en bounded zodat een hangende Mailgun-call
    de 06:00-run niet stalt). Bij een fout faalt deze functie soft (``False``).
    """
    # Step 1: create payment link (only for unpaid invoices).
    # Bij automatische incasso bewust GEEN betaallink: de klant hoeft niets te
    # doen en een knop zou hem laten dubbelbetalen. De mail draagt dan de
    # afschrijf-regel; hij is de vooraankondiging van de incasso.
    from payments.services_direct_debit import invoice_will_be_debited

    wordt_afgeschreven = invoice_will_be_debited(invoice)
    payment_url = None
    if not invoice.is_paid and not wordt_afgeschreven:
        payment_url = create_invoice_payment_link(invoice)

    # Step 2: get recipient email
    snapshot = invoice.recipient_snapshot or {}
    recipient_email = snapshot.get("email", "")
    if not recipient_email:
        logger.warning(
            "invoice_email_no_recipient",
            extra={"invoice_number": invoice.invoice_number},
        )
        return False

    # Step 3: ensure PDF exists
    _ensure_pdf(invoice)

    # Step 4-5: context en templates in de opgeslagen factuurtaal (COMMIT_76), via
    # dezelfde vaste context als het queuepad; zonder context (vlag uit) NL zoals vroeger.
    from notifications.email_queue.render_language import presentatietaal
    from notifications.services.communication_context import context_voor_queue

    mail_context = context_voor_queue(
        tenant=invoice.tenant,
        event_key=f"invoice-send:{invoice.id}",
        recipient=recipient_email,
        invoice=invoice,
    )
    with presentatietaal(mail_context.language if mail_context else "nl"):
        ctx = _build_invoice_email_context(invoice, payment_url)
        ctx["direct_debit_notice"] = wordt_afgeschreven
        subject = factuur_onderwerp(invoice)
        ctx["subject"] = subject
        html_body = render_to_string("emails/invoice_email.html", ctx)
        plain_body = render_to_string("emails/invoice_email.txt", ctx)

    # Step 6: build email with PDF attachment
    tenant = invoice.tenant
    msg = EmailMultiAlternatives(
        subject=subject,
        body=plain_body,
        from_email=_get_from_email(tenant),
        to=[recipient_email],
    )
    msg.attach_alternative(html_body, "text/html")

    apply_routing(msg, tenant)

    if invoice.pdf_file:
        invoice.pdf_file.open("rb")
        pdf_content = invoice.pdf_file.read()
        invoice.pdf_file.close()
        msg.attach(
            f"factuur-{invoice.invoice_number}.pdf",
            pdf_content,
            "application/pdf",
        )

    _set_tracking_metadata(msg, invoice, "invoice", mail_context)
    msg.connection = connection_for(tenant)

    # Step 7: send
    try:
        msg.send()
    except Exception:
        logger.exception(
            "invoice_email_send_failed",
            extra={"invoice_number": invoice.invoice_number},
        )
        return False

    # Step 8-9: mark as sent + accounting sync (gedeeld met het cron-enqueue-pad)
    _finalize_sent_invoice(invoice)

    logger.info(
        "invoice_email_sent",
        extra={
            "invoice_number": invoice.invoice_number,
            "to": recipient_email,
        },
    )
    return True


def _finalize_sent_invoice(invoice: Invoice) -> None:
    """Markeer een factuur als verstuurd/ingepland en sync naar de boekhouding.

    Gedeeld door het web-pad (``send_invoice_email``, synchrone send) en het cron-pad
    (``enqueue_invoice_email``, async via de mail-queue): zodra de mail de deur uit is
    of in de queue staat, krijgt de factuur ``sent_at`` en gaat de accounting-sync af
    (fire-and-forget, respecteert ``sync_frequency``). Eén bron, geen drift.
    """
    invoice.sent_at = timezone.now()
    invoice.save(update_fields=["sent_at", "updated_at"])

    try:
        from orders.services.accounting_sync import (
            get_accounting_config,
            is_self_booked,
            sync_invoice,
        )

        config = get_accounting_config(invoice.tenant)
        if config and config.sync_frequency == "per_invoice":
            sync_invoice(invoice)
        elif config and config.sync_frequency != "off" and not is_self_booked(invoice):
            # Markeer als pending zodat batch-cron het oppakt
            invoice.accounting_sync_status = "pending"
            invoice.save(update_fields=["accounting_sync_status"])
    except Exception:
        logger.exception("accounting_sync_after_invoice_email_failed")


def enqueue_invoice_email(invoice: Invoice, *, countdown: float = 0.0) -> bool:
    """Persisteer PDF + betaallink (rw container) en zet de factuurmail in de queue.

    Het cron-pad-equivalent van ``send_invoice_email``: de PDF en de Mollie-betaallink
    worden hier (in de cron/web-container met rw media) gepersisteerd; renderen +
    versturen gebeurt async in de mail-worker via de ``invoice_send``-renderer, met
    rate-limiting, pacing, idempotency en dead-letter. Daarmee verdwijnt de
    read-only-media-crash uit het verzendpad.

    Soft-fail (spiegelt ``send_invoice_email``): een fout in de persist/enqueue-stap
    geeft ``False`` (caller telt ``not_sent``), nooit een exception die de hele run
    breekt. Bij succes geldt de factuur als ingepland (``sent_at`` via de gedeelde
    ``_finalize_sent_invoice``); de queue verzorgt de bezorging, de dead-letter de
    mislukkingen.
    """
    from notifications.email_queue.enqueue import enqueue

    snapshot = invoice.recipient_snapshot or {}
    recipient_email = snapshot.get("email", "")
    if not recipient_email:
        logger.warning(
            "invoice_email_no_recipient",
            extra={"invoice_number": invoice.invoice_number},
        )
        return False

    try:
        # Betaallink + PDF vooraf persisteren: de worker leest alleen (heeft :ro media
        # en doet geen Mollie-call). Zie de invoice_send-renderer (COMMIT_07).
        # Bij automatische incasso geen betaallink: de klant hoeft niets te doen.
        from payments.services_direct_debit import invoice_will_be_debited

        if not invoice.is_paid and not invoice_will_be_debited(invoice):
            create_invoice_payment_link(invoice)
        _ensure_pdf(invoice)
        from notifications.services.communication_context import context_voor_queue

        key = f"invoice-send:{invoice.id}"
        # Taal van de opgeslagen factuur, vast per event en ontvanger (COMMIT_76).
        context = context_voor_queue(
            tenant=invoice.tenant, event_key=key, recipient=recipient_email, invoice=invoice
        )
        enqueue(
            tenant_id=invoice.tenant_id,
            mail_type="invoice_send",
            recipient=recipient_email,
            context_ids={"invoice_id": invoice.id},
            idempotency_key=key,
            countdown=countdown,
            communication_context=context,
        )
    except Exception:
        logger.exception(
            "invoice_email_enqueue_failed",
            extra={"invoice_number": invoice.invoice_number},
        )
        return False

    _finalize_sent_invoice(invoice)

    logger.info(
        "invoice_email_enqueued",
        extra={
            "invoice_number": invoice.invoice_number,
        },
    )
    return True


def send_credit_note_email(
    invoice: Invoice,
    original_number: str,
    correction_lines: list[dict[str, str]] | None = None,
) -> bool:
    """Send credit note email with PDF attachment.

    Returns True if email was sent successfully.
    """
    snapshot = invoice.recipient_snapshot or {}
    recipient_email = snapshot.get("email", "")
    if not recipient_email:
        logger.warning(
            "credit_note_email_no_recipient",
            extra={"invoice_number": invoice.invoice_number},
        )
        return False

    _ensure_pdf(invoice)

    # Taal van de opgeslagen creditfactuur (kopie van de oorspronkelijke, COMMIT_64), net als
    # de factuurmail (76T008); zonder context (uitrol uit) NL zoals vroeger.
    from notifications.context._helpers import _format_price
    from notifications.email_queue.render_language import presentatietaal
    from notifications.services.communication_context import context_voor_queue
    from orders.services.credit_refund_text import credit_refund_mail_context

    mail_context = context_voor_queue(
        tenant=invoice.tenant,
        event_key=f"credit-send:{invoice.id}",
        recipient=recipient_email,
        invoice=invoice,
    )
    with presentatietaal(mail_context.language if mail_context else "nl"):
        ctx = _build_invoice_email_context(invoice)
        subject = creditfactuur_onderwerp(invoice)
        ctx["subject"] = subject
        ctx["original_number"] = original_number
        ctx["credit_note_number"] = invoice.invoice_number
        ctx["correction_lines"] = correction_lines or []
        ctx["credit_amount"] = f"{abs(invoice.total_incl_vat):.2f}"
        ctx["correction_reason"] = invoice.correction_reason or ""
        ctx.update(credit_refund_mail_context(invoice))
        # Zelfde bedrag, notatie in de mailtaal ("4,50"; EN "4.50"); NL gelijk aan de badge.
        ctx["credit_amount_display"] = _format_price(abs(invoice.total_incl_vat))
        html_body = render_to_string("emails/credit_note_email.html", ctx)
        plain_body = render_to_string("emails/credit_note_email.txt", ctx)

    tenant = invoice.tenant
    msg = EmailMultiAlternatives(
        subject=subject,
        body=plain_body,
        from_email=_get_from_email(tenant),
        to=[recipient_email],
    )
    msg.attach_alternative(html_body, "text/html")

    apply_routing(msg, tenant)

    if invoice.pdf_file:
        invoice.pdf_file.open("rb")
        pdf_content = invoice.pdf_file.read()
        invoice.pdf_file.close()
        msg.attach(
            f"creditnota-{invoice.invoice_number}.pdf",
            pdf_content,
            "application/pdf",
        )

    _set_tracking_metadata(msg, invoice, "credit_invoice", mail_context)
    msg.connection = connection_for(tenant)

    try:
        msg.send()
    except Exception:
        logger.exception(
            "credit_note_email_send_failed",
            extra={"invoice_number": invoice.invoice_number},
        )
        return False

    invoice.sent_at = timezone.now()
    invoice.save(update_fields=["sent_at", "updated_at"])

    # Accounting sync (fire-and-forget, respects sync_frequency)
    try:
        from orders.services.accounting_sync import (
            get_accounting_config,
            is_self_booked,
            sync_invoice,
        )

        config = get_accounting_config(invoice.tenant)
        if config and config.sync_frequency == "per_invoice":
            sync_invoice(invoice)
        elif config and config.sync_frequency != "off" and not is_self_booked(invoice):
            invoice.accounting_sync_status = "pending"
            invoice.save(update_fields=["accounting_sync_status"])
    except Exception:
        logger.exception("accounting_sync_after_credit_note_email_failed")

    logger.info(
        "credit_note_email_sent",
        extra={
            "invoice_number": invoice.invoice_number,
            "original_number": original_number,
        },
    )
    return True


# ---------------------------------------------------------------------------
# Generation summary email (for cron command)
# ---------------------------------------------------------------------------


def send_invoice_generation_summary(
    tenant: Any,
    stats: Any,
    *,
    credit_refund_failures: list[dict[str, str]] | None = None,
) -> bool:
    """Send invoice generation summary email to tenant admin.

    Called by the generate_invoices management command after processing.
    Only sends if there's something to report (created/sent/errors > 0).

    Returns True if email was sent successfully.
    """
    recipient_email = (tenant.notification_email or "").strip()
    if not recipient_email:
        logger.info(
            "invoice_summary_no_email",
            extra={"tenant": tenant.slug},
        )
        return False

    today = timezone.now().date()
    auto_send = getattr(tenant, "auto_send_invoices", False)

    ctx = {
        "tenant_name": tenant.name,
        "date": date_format(today, "j F Y"),
        "auto_send": auto_send,
        "stats_created": stats.created,
        "stats_sent": stats.sent,
        "stats_skipped": stats.skipped,
        "stats_errors": stats.errors,
        "invoices": stats.invoices,
        # Backoffice van deze tenant; SITE_URL is globaal en wees op prod naar een dode host.
        "invoice_list_url": f"{tenant.get_backoffice_url()}/orders/facturen/",
        "credit_refund_failures": credit_refund_failures or [],
    }

    subject = f"Facturatie-samenvatting - {today.strftime('%d/%m/%Y')}"

    html_body = render_to_string("emails/invoice_generation_summary.html", ctx)
    plain_body = render_to_string("emails/invoice_generation_summary.txt", ctx)

    msg = EmailMultiAlternatives(
        subject=subject,
        body=plain_body,
        from_email=_get_from_email(tenant),
        to=[recipient_email],
    )
    msg.attach_alternative(html_body, "text/html")

    apply_routing(msg, tenant)
    msg.connection = connection_for(tenant)

    try:
        msg.send()
    except Exception:
        logger.exception(
            "invoice_summary_email_failed",
            extra={"tenant": tenant.slug},
        )
        return False

    logger.info(
        "invoice_summary_email_sent",
        extra={"tenant": tenant.slug, "to": recipient_email},
    )
    return True
