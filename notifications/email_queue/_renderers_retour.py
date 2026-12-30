"""Renderers voor de retourmails (docs/features/retour.md)."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from notifications.context._helpers import _format_price, _in_mailtaal
from notifications.email_queue.tasks import EmailAttachment
from notifications.templatetags.mail_taal import mail_bedrag


@_in_mailtaal
def render_retour_label(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str, EmailAttachment]:
    """Mail "Je retourlabel staat klaar" met het label als PDF-bijlage.

    Onderwerp en knop in de mailtaal (76T004).

    Fail-closed: geen retour van deze tenant of geen label = dead-letter, nooit een
    mail zonder label. De bijlage krijgt een schone naam, niet de onraadbare media-naam.
    """
    from django.template.loader import render_to_string

    from branding.models import BrandKit
    from notifications.context._brand import build_email_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Retour

    retour_id = context_ids.get("retour_id")
    if retour_id is None:
        raise MailgunPermanent("retour_label renderer needs context_ids['retour_id']")
    retour = (
        Retour.objects.filter(pk=retour_id, tenant_id=tenant_id)
        .select_related("tenant", "order__customer", "zending")
        .first()
    )
    if retour is None or retour.zending is None or not retour.zending.label_pdf:
        raise MailgunPermanent(f"retour_label: retour {retour_id} zonder label")
    order = retour.order
    context = build_email_context(order, retour.tenant, BrandKit.load(retour.tenant))
    nummer = order.order_number or ""
    context.update(
        {
            "subject": gettext("Je retourlabel staat klaar (#%(nummer)s)") % {"nummer": nummer},
            "order_number": nummer,
            "regels": [
                f"{regel.aantal}x {regel.orderregel.product.name}"
                for regel in retour.regels.select_related("orderregel__product")
            ],
            "cta_url": context.get("status_url", ""),
            "cta_text": gettext("Bekijk je retour"),
        }
    )
    html_body = render_to_string("emails/retour_label.html", context)
    label = retour.zending.label_pdf
    label.open("rb")
    try:
        pdf = label.read()
    finally:
        label.close()
    bijlage = (f"retourlabel-{nummer}.pdf", pdf, "application/pdf")
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(retour.tenant),
        bijlage,
    )


def _retour_context(
    tenant_id: int, context_ids: dict[str, int], mail_type: str
) -> tuple[Any, dict[str, Any]]:
    """Retour van deze tenant plus de basiscontext; geen retour = geen mail (dead-letter)."""
    from branding.models import BrandKit
    from notifications.context._brand import build_email_context
    from notifications.exceptions import MailgunPermanent
    from orders.models import Retour

    retour_id = context_ids.get("retour_id")
    retour = (
        Retour.objects.filter(pk=retour_id, tenant_id=tenant_id)
        .select_related("tenant", "order__customer", "creditfactuur")
        .first()
        if retour_id is not None
        else None
    )
    if retour is None:
        raise MailgunPermanent(
            f"{mail_type}: retour {retour_id} niet gevonden voor tenant {tenant_id}"
        )
    context = build_email_context(retour.order, retour.tenant, BrandKit.load(retour.tenant))
    context["order_number"] = retour.order.order_number or ""
    context["cta_url"] = context.get("status_url", "")
    return retour, context


def _regels(retour: Any, *, ontvangen: bool) -> list[str]:
    regels = []
    for regel in retour.regels.select_related("orderregel__product"):
        aantal = regel.ontvangen_aantal if ontvangen else regel.aantal
        if aantal:
            regels.append(f"{aantal}x {regel.orderregel.product.name}")
    return regels


@_in_mailtaal
def render_retour_aangemeld(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Mail "Je retour is aangemeld": met betaalknop, of zonder bij een gratis retour.

    Onderwerp, knop en labelprijs in de mailtaal (76T003).
    """
    from django.template.loader import render_to_string

    from core.services.bestelproces import shipping_fee_for_display
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import RetourStatus

    retour, context = _retour_context(tenant_id, context_ids, "retour_aangemeld")
    if retour.status == RetourStatus.GEANNULEERD:
        raise MailgunPermanent(f"retour_aangemeld: retour {retour.pk} is geannuleerd")
    prijs = (
        None
        if retour.gratis
        else shipping_fee_for_display(retour.tenant, None, None, "retourlabel")
    )
    context.update(
        {
            "subject": gettext("Je retour is aangemeld (#%(nummer)s)")
            % {"nummer": context["order_number"]},
            "regels": _regels(retour, ontvangen=False),
            "gratis": retour.gratis,
            "labelprijs": mail_bedrag(_format_price(prijs.price), "€ ") if prijs else "",
            "cta_text": (
                gettext("Bekijk je retour") if retour.gratis else gettext("Betaal je retourlabel")
            ),
        }
    )
    html_body = render_to_string("emails/retour_aangemeld.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(retour.tenant),
    )


@_in_mailtaal
def render_retour_terugbetaald(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str, EmailAttachment | None]:
    """Mail "We hebben je retour ontvangen": wat binnen is, het bedrag en de route, met de creditfactuur.

    Onderwerp en bedrag in de mailtaal (76T005).
    """
    from django.template.loader import render_to_string

    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.services.credit_refund_text import credit_refund_mail_context

    retour, context = _retour_context(tenant_id, context_ids, "retour_terugbetaald")
    creditfactuur = retour.creditfactuur
    if creditfactuur is None:
        raise MailgunPermanent(f"retour_terugbetaald: retour {retour.pk} zonder creditfactuur")
    context.update(credit_refund_mail_context(creditfactuur))
    context.update(
        {
            "subject": gettext("We hebben je retour ontvangen (#%(nummer)s)")
            % {"nummer": context["order_number"]},
            "regels": _regels(retour, ontvangen=True),
            "bedrag": mail_bedrag(_format_price(abs(creditfactuur.total_incl_vat)), "€ "),
        }
    )
    html_body = render_to_string("emails/retour_terugbetaald.html", context)
    bijlage: EmailAttachment | None = None
    if creditfactuur.pdf_file:
        creditfactuur.pdf_file.open("rb")
        try:
            bijlage = (
                f"creditfactuur-{creditfactuur.invoice_number}.pdf",
                creditfactuur.pdf_file.read(),
                "application/pdf",
            )
        finally:
            creditfactuur.pdf_file.close()
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(retour.tenant),
        bijlage,
    )
