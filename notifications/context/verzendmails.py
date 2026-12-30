"""Context voor de ingepakt-mail (docs/features/verzendkoppeling.md, "Mails bij verzenden").

De tekst komt van de bakkerij of uit onze standaard, met veilige invulvelden
(``notifications.services.verzendmail_tekst``); nooit uitgevoerd als template.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, pgettext

from branding.models import BrandKit
from core.services.host_urls import host_url
from notifications.context._brand import build_email_context
from notifications.context._helpers import (
    _build_product_lines,
    _in_mailtaal,
    absolute_static_url,
)
from notifications.services.verzendmail_tekst import (
    INGEPAKT,
    ONDERWEG,
    dagkoppen,
    mail_waarden,
    splits_aanhef,
    tekst_in_taal,
    vul_in_html,
    vul_in_tekst,
)

if TYPE_CHECKING:
    from orders.models import Order


def _absolute_url(pad: str, shop_domain: str) -> str:
    return f"{host_url(shop_domain)}{pad}" if pad.startswith("/") and shop_domain else pad


# Stappen in de mail; per mail welke stap nu is (de stappen ervoor zijn klaar).
_STAPPEN = ("Besteld", "Ingepakt", "Onderweg", "Bezorgd")


@_in_mailtaal
def _stappen(nu: str) -> list[dict[str, Any]]:
    """De vier stappen; het label in de mailtaal (76T001), zoals op de statuspagina."""
    labels = {
        "Besteld": pgettext("verzendstap", "Besteld"),
        "Ingepakt": pgettext("verzendstap", "Ingepakt"),
        "Onderweg": pgettext("verzendstap", "Onderweg"),
        "Bezorgd": pgettext("verzendstap", "Bezorgd"),
    }
    index = _STAPPEN.index(nu)
    return [
        {
            "naam": labels[naam],
            "staat": "nu" if i == index else ("klaar" if i < index else "nog"),
            "lijn_links": 0 < i <= index,
            "lijn_rechts": i < index,
        }
        for i, naam in enumerate(_STAPPEN)
    ]


def _deel(order: Order, instelling: Any, soort: str, deel: str, al_verzonden: bool) -> Any:
    """(tekst, waarden): de dagwoorden in dezelfde taal als de tekst (76T016).

    De mailtaal is de actieve taal (de worker rendert onder de vastgelegde context).
    """
    from django.utils import translation

    from core.language_policy import normalize_language

    mailtaal = normalize_language(translation.get_language()) or "nl"
    tekst, taal = tekst_in_taal(instelling, soort, deel, mailtaal)
    return tekst, mail_waarden(order, al_verzonden=al_verzonden, taal=taal)


def _onderwerp(order: Order, instelling: Any, soort: str, al_verzonden: bool = False) -> str:
    tekst, waarden = _deel(order, instelling, soort, "onderwerp", al_verzonden)
    return vul_in_tekst(tekst, waarden)


def _aanhef_en_tekst(
    order: Order, instelling: Any, soort: str, al_verzonden: bool = False
) -> dict[str, Any]:
    """Aanhef als kop (platte tekst, de template escapet) en de rest als veilige HTML."""
    tekst, waarden = _deel(order, instelling, soort, "tekst", al_verzonden)
    aanhef, rest = splits_aanhef(tekst)
    return {"aanhef": vul_in_tekst(aanhef, waarden), "tekst_html": vul_in_html(rest, waarden)}


def verzendmail_opmaak(order: Order, instelling: Any, nu: str) -> dict[str, Any]:
    """Warme opmaak van de verzendmails (mockup ``verzendflow_een_scherm/mails_v2.html``).

    Foto bovenaan = de vaste foto van de bakkerij (bij upload bijgesneden tot strook), bij de
    groet het vierkantje daaruit; zonder eigen foto geen foto (de producten staan al in
    "Dit zit erin"). Stappen met het scheve MadeFlow-vinkje; "nog niet" is het lege vierkantje.
    """
    domein = order.tenant.get_shop_domain() or ""
    regels = _build_product_lines(order, domein, zonder_verzendkosten=True)
    eigen = _absolute_url(instelling.foto.url, domein) if instelling and instelling.foto else ""
    rond = instelling.foto_rond if instelling and instelling.foto else None
    return {
        "held_foto_url": eigen,
        "groet_foto_url": _absolute_url(rond.url, domein) if rond else "",
        "doos_regels": regels,
        "stappen": _stappen(nu),
        "status_icon_leeg_url": absolute_static_url("img/email/status-leeg.png", domein),
    }


def verzendmail_instelling(order: Order) -> Any:
    """De verzendmailinstelling met de eigen tekst in de taal waarin de mail rendert.

    De worker rendert onder de taal van de vastgelegde mailcontext (COMMIT_68); zonder
    context is dat NL. Een geldige vertaling vervangt de eigen tekst alleen in het geheugen
    (COMMIT_75); verouderd of ontbrekend blijft de NL-tekst, leeg blijft onze standaard.
    """
    from django.utils import translation

    from core.language_policy import normalize_language
    from core.services.translated_content import resolve_translations, toon_op_instantie
    from notifications.models import Verzendmails
    from notifications.translation_models import VerzendmailsTranslation

    instelling = Verzendmails.objects.for_tenant(order.tenant).first()
    taal = normalize_language(translation.get_language()) or "nl"
    if instelling is not None and taal != "nl":
        texts = resolve_translations(
            tenant=order.tenant,
            language=taal,
            kind="verzendmails",
            sources=[instelling],
            translation_model=VerzendmailsTranslation,
            relation="verzendmails",
        )
        toon_op_instantie(texts, "verzendmails", instelling)
    return instelling


def build_order_ingepakt_context(order: Order) -> dict[str, Any]:
    """Context voor ``emails/order_ingepakt.html``. Leest de orderregels voor ``{inhoud}``.

    Preheader en dagkoppen in de mailtaal (76T017), de tekst zoals ``_aanhef_en_tekst``.
    """
    tenant = order.tenant
    context = build_email_context(order, tenant, BrandKit.load(tenant))
    instelling = verzendmail_instelling(order)
    verzenddag_kop, aankomst_kop = dagkoppen(order)
    context.update(
        {
            "subject": _onderwerp(order, instelling, INGEPAKT),
            "preheader": gettext("Bestelling %(nummer)s is ingepakt")
            % {"nummer": order.order_number},
            "order_number": order.order_number or "",
            **_aanhef_en_tekst(order, instelling, INGEPAKT),
            "brievenbuspakje": order.shipping_method == "brievenbuspakje",
            "ondertekening": (instelling.ondertekening if instelling else "") or tenant.name,
            "verzenddag_kop": verzenddag_kop,
            "aankomst_kop": aankomst_kop,
            **verzendmail_opmaak(order, instelling, "Ingepakt"),
        }
    )
    return context


def post_onderweg_tekst(order: Order) -> dict[str, Any]:
    """Onderwerp, tekst en ondertekening van de onderweg-mail bij een post-bestelling.

    Alleen voor ``build_order_shipped_context`` (post-tak); andere bezorgingen raken dit niet.
    """
    instelling = verzendmail_instelling(order)
    return {
        "subject": _onderwerp(order, instelling, ONDERWEG, al_verzonden=True),
        **_aanhef_en_tekst(order, instelling, ONDERWEG, al_verzonden=True),
        "ondertekening": (instelling.ondertekening if instelling else "") or order.tenant.name,
        **verzendmail_opmaak(order, instelling, "Onderweg"),
    }
