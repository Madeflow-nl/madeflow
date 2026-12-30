"""Context voor de ontvangstbevestiging van een herroeping (docs/features/herroeping.md, Mails).

Zelfde warme opmaak als de verzendmails (``notifications/context/verzendmails.py``): foto
van de bakkerij, aanhef als kop, stappen met het scheve MadeFlow-vinkje, "Dit herroep je"
met productfoto's en de groet. Leest alleen.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, pgettext

from branding.models import BrandKit
from core.services.host_urls import host_url
from notifications.context._brand import build_email_context
from notifications.context._helpers import (
    _format_price,
    _get_product_image_url,
    _in_mailtaal,
    absolute_static_url,
)
from notifications.templatetags.mail_taal import mail_bedrag

# Per situatie de vier stappen; "Herroepen" is altijd de stap van nu.
_STAPPEN = {
    "voor": ("Besteld", "Herroepen", "Niet verstuurd", "Geld terug"),
    "retour": ("Herroepen", "Label betalen", "Teruggestuurd", "Geld terug"),
    "contact": ("Herroepen", "Bakkerij belt", "Teruggestuurd", "Geld terug"),
}


def _stap_labels() -> dict[str, str]:
    """Label per stap in de mailtaal (76T006); "Besteld" zoals in de verzendmails."""
    return {
        "Besteld": pgettext("verzendstap", "Besteld"),
        "Herroepen": pgettext("herroepstap", "Herroepen"),
        "Niet verstuurd": pgettext("herroepstap", "Niet verstuurd"),
        "Geld terug": pgettext("herroepstap", "Geld terug"),
        "Label betalen": pgettext("herroepstap", "Label betalen"),
        "Teruggestuurd": pgettext("herroepstap", "Teruggestuurd"),
        "Bakkerij belt": pgettext("herroepstap", "Bakkerij belt"),
    }


def _stappen(situatie: str) -> list[dict[str, Any]]:
    namen = _STAPPEN[situatie]
    nu = namen.index("Herroepen")
    labels = _stap_labels()
    return [
        {
            "naam": labels[naam],
            "staat": "nu" if i == nu else ("klaar" if i < nu else "nog"),
            "lijn_links": 0 < i <= nu,
            "lijn_rechts": i < nu,
        }
        for i, naam in enumerate(namen)
    ]


def _regels(herroeping: Any, domein: str) -> list[dict[str, Any]]:
    from orders.services.herroeping_verwerken import regel_naam

    regels = []
    for regel in herroeping.regels.select_related(
        "orderregel__product", "orderregel__product__parent"
    ).order_by("pk"):
        product = regel.orderregel.product if regel.orderregel else None
        foto = _get_product_image_url(product, domein) if product else ""
        if product and not foto and product.parent:
            foto = _get_product_image_url(product.parent, domein)
        naam = regel_naam(regel)
        regels.append(
            {
                "product_name": naam,
                "product_image_url": foto,
                "quantity": regel.aantal,
            }
        )
    return regels


def _foto(instelling: Any, domein: str) -> dict[str, str]:
    """Foto van de bakkerij zoals in de verzendmails; zonder eigen foto geen foto."""
    if not instelling or not instelling.foto:
        return {"held_foto_url": "", "groet_foto_url": ""}

    def absoluut(pad: str) -> str:
        return f"{host_url(domein)}{pad}" if pad.startswith("/") and domein else pad

    rond = instelling.foto_rond
    return {
        "held_foto_url": absoluut(instelling.foto.url),
        "groet_foto_url": absoluut(rond.url) if rond else "",
    }


def _label_zin(tenant: Any) -> str:
    """Hele zin met de labelprijs als die bekend is (geen losse fragmenten in de template)."""
    from core.services.bestelproces import shipping_fee_for_display

    prijs = shipping_fee_for_display(tenant, None, None, "retourlabel")
    if prijs is None:
        return gettext("Stuur de producten terug met een retourlabel.")
    bedrag = mail_bedrag(_format_price(prijs.price), "€ ")
    return gettext("Stuur de producten terug met een retourlabel van %(bedrag)s.") % {
        "bedrag": bedrag
    }


@_in_mailtaal
def build_herroeping_ontvangen_context(herroeping: Any) -> dict[str, Any]:
    """Context voor ``emails/herroeping_ontvangen.html``.

    Onderwerp, preheader, stappen, labelzin en knop in de mailtaal (76T006).
    """
    from notifications.models import Verzendmails
    from orders.services.herroeping import ontvangen_tekst
    from orders.services.herroeping_verwerken import geld_binnen

    order, tenant = herroeping.order, herroeping.tenant
    domein = tenant.get_shop_domain() or ""
    context = build_email_context(order, tenant, BrandKit.load(tenant))
    instelling = Verzendmails.objects.for_tenant(tenant).first()
    if herroeping.voor_verzending:
        situatie = "voor"
    else:
        situatie = "retour" if herroeping.retour_id else "contact"
    nummer = order.order_number or ""
    context.update(
        {
            "subject": gettext("We hebben je herroeping ontvangen (%(nummer)s)")
            % {"nummer": nummer},
            "preheader": gettext("Ontvangen op %(moment)s")
            % {"moment": ontvangen_tekst(herroeping)},
            "order_number": nummer,
            "ontvangen_op": ontvangen_tekst(herroeping),
            "doos_regels": _regels(herroeping, domein),
            "toelichting": herroeping.toelichting,
            "situatie": situatie,
            "hele_bestelling": herroeping.hele_bestelling,
            "geld_binnen": geld_binnen(order),
            "stappen": _stappen(situatie),
            "status_icon_leeg_url": absolute_static_url("img/email/status-leeg.png", domein),
            "ondertekening": (instelling.ondertekening if instelling else "") or tenant.name,
            "cta_url": context.get("status_url", "") if situatie == "retour" else "",
            "cta_text": gettext("Betaal je retourlabel"),
            "label_zin": _label_zin(tenant) if situatie == "retour" else "",
            **_foto(instelling, domein),
        }
    )
    return context
