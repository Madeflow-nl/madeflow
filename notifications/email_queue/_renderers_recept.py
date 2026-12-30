"""Renderer voor de recept-mail met de pdf als bijlage (docs/features/digitale-download.md)."""

from __future__ import annotations

from django.utils.text import slugify

from core.services.host_urls import host_url
from notifications.email_queue.tasks import EmailAttachment

_RECEPT_ACHTERVOEGSEL = ", recept"


def _recept_titel(naam: str) -> str:
    """Kop in de mail: "Speltbrood, recept" wordt "Speltbrood"; andere namen blijven."""
    if naam.lower().endswith(_RECEPT_ACHTERVOEGSEL):
        return naam[: -len(_RECEPT_ACHTERVOEGSEL)].strip() or naam
    return naam


def _absoluut(url: str, domein: str) -> str:
    """Mailclients kennen geen relatieve url: zet het winkeldomein ervoor."""
    if url.startswith("/") and domein:
        return f"{host_url(domein)}{url}"
    return url


def render_recept_download(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str, EmailAttachment]:
    """Mail "Je recept: <naam>": foto, voorbeeld van het blad, downloadknop en de pdf als bijlage.

    Fail-closed: geen regel van deze tenant, geen digitaal product, geen pdf of een
    pdf boven ``MAX_DOWNLOAD_BYTES`` = dead-letter, nooit een mail zonder recept. De
    bijlage krijgt een schone naam uit de productnaam, niet de onraadbare media-naam.
    Foto, voorbeeld en downloadlink zijn absolute urls op het winkeldomein; zonder
    foto of voorbeeld laat de mail dat blok weg.
    """
    from django.template.loader import render_to_string
    from django.utils import translation
    from django.utils.translation import gettext

    from branding.models import BrandKit
    from core.validators import MAX_DOWNLOAD_BYTES
    from notifications.context._brand import build_email_context
    from notifications.context._helpers import _get_product_image_url
    from notifications.email_queue.render_language import huidige_presentatietaal
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import OrderLine
    from products.services.download_language import kies_download
    from products.services.download_voorbeeld import download_voorbeeld_url

    regel_id = context_ids.get("order_line_id")
    if regel_id is None:
        raise MailgunPermanent("recept_download renderer needs context_ids['order_line_id']")
    regel = (
        OrderLine.objects.filter(pk=regel_id, order__tenant_id=tenant_id)
        .select_related("order__tenant", "order__customer", "product")
        .first()
    )
    product = regel.product if regel is not None else None
    if regel is None or product is None or not product.is_digitaal or not product.download_bestand:
        raise MailgunPermanent(f"recept_download: regel {regel_id} zonder recept-pdf")
    # De pdf in de ordertaal als de bakker die aanleverde, anders de hoofd-pdf (COMMIT_87).
    gekozen = kies_download(product, regel.order.language)
    if gekozen is None:
        raise MailgunPermanent(f"recept_download: regel {regel_id} zonder recept-pdf")
    if gekozen.bestand.size > MAX_DOWNLOAD_BYTES:
        # Een te grote pdf (van voor de grens) weigert Postmark toch; niet blijven proberen.
        raise MailgunPermanent(f"recept_download: pdf van regel {regel_id} te groot voor een mail")
    order = regel.order
    context = build_email_context(order, order.tenant, BrandKit.load(order.tenant))
    domein = order.tenant.get_shop_domain() or ""
    titel = _recept_titel(product.name)
    # Onderwerp in de presentatietaal van de mail (87T001); buiten een mailrender NL.
    with translation.override(huidige_presentatietaal()):
        onderwerp = gettext("Je recept: %(titel)s") % {"titel": titel}
    context.update(
        {
            "subject": onderwerp,
            "recept_titel": titel,
            "recept_zin": product.short_description,
            "foto_url": _get_product_image_url(product, domein),
            "voorbeeld_url": _absoluut(download_voorbeeld_url(product), domein),
            "download_url": _absoluut(gekozen.bestand.url, domein),
            # Werkelijke taal van de pdf ("" = onbekend), als hreflang op de link.
            "download_taal": gekozen.taal,
        }
    )
    html_body = render_to_string("emails/recept_download.html", context)
    bestand = gekozen.bestand
    bestand.open("rb")
    try:
        pdf = bestand.read()
    finally:
        bestand.close()
    naam = slugify(product.name) or "recept"
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(order.tenant),
        (f"{naam}.pdf", pdf, "application/pdf"),
    )
