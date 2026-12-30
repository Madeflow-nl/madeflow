"""Teksten van de mails bij verzenden per post, met veilige invulvelden.

Zie docs/features/verzendkoppeling.md, "Mails bij verzenden".

Waarheids-contract:
- De bakker schrijft gewone tekst. Alleen de sleutels in ``INVULVELDEN`` worden vervangen;
  de tekst wordt nooit als Django-template uitgevoerd (geen ``Template(...)``), dus
  ``{{ ... }}`` of ``{% ... %}`` blijft letterlijke tekst.
- HTML: eerst de hele bakkerstekst escapen, dan de ge-escapete waarden invullen, dan
  regeleindes naar ``<p>``/``<br>``. Wat de bakker of de klant typt, komt nooit als HTML
  in de mail.
- Fail-closed: een leeg veld of een opgeslagen tekst met een onbekend invulveld geeft onze
  standaardtekst, nooit een mail met een kale ``{...}``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.html import escape, linebreaks
from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext, gettext_noop, pgettext

logger = logging.getLogger(__name__)

INGEPAKT = "ingepakt"
ONDERWEG = "onderweg"

INVULVELDEN = ("voornaam", "inhoud", "verzenddag", "aankomst", "bestelnummer")
# Welke invulvelden per mail zinnig zijn (de chips op de instellingenkaart).
INVULVELDEN_PER_MAIL = {
    INGEPAKT: INVULVELDEN,
    ONDERWEG: ("voornaam", "inhoud", "aankomst", "bestelnummer"),
}

# Onze standaard per alinea, NL-bron van de vertaling (76T016); de bakker ziet de NL-tekst.
_STANDAARD_ALINEAS: dict[str, dict[str, tuple[str, ...]]] = {
    INGEPAKT: {
        "onderwerp": (gettext_noop("{voornaam}, je bestelling zit in de doos"),),
        "tekst": (
            gettext_noop("Hoi {voornaam},"),
            gettext_noop(
                "Net met zorg in de doos: {inhoud}. We versturen hem {verzenddag}, "
                "dus naar verwachting ligt hij {aankomst} bij je."
            ),
            gettext_noop("Zodra je pakje onderweg is, laten we het je weten."),
        ),
    },
    ONDERWEG: {
        "onderwerp": (gettext_noop("Je pakje is onderweg naar je toe"),),
        "tekst": (
            gettext_noop("Hoi {voornaam},"),
            gettext_noop(
                "Je pakje is net op weg gegaan. Het komt naar verwachting {aankomst} bij je aan."
            ),
        ),
    },
}
STANDAARD: dict[str, dict[str, str]] = {
    soort: {deel: "\n\n".join(alineas) for deel, alineas in delen.items()}
    for soort, delen in _STANDAARD_ALINEAS.items()
}

_VELD = re.compile(r"\{([^{}]*)\}")


def onbekende_invulvelden(tekst: str) -> list[str]:
    """Namen tussen accolades die we niet kennen, in volgorde, zonder dubbelen."""
    gezien: list[str] = []
    for naam in _VELD.findall(tekst or ""):
        if naam not in INVULVELDEN and naam not in gezien:
            gezien.append(naam)
    return gezien


def effectieve_tekst(instelling: Any | None, soort: str, deel: str) -> str:
    """De tekst die echt gebruikt wordt: die van de bakker, of onze standaard.

    ``soort`` is ``ingepakt`` of ``onderweg``; ``deel`` is ``onderwerp`` of ``tekst``.
    """
    # audit: geen gebruikersactie - leest een instelling
    eigen = (getattr(instelling, f"{soort}_{deel}", "") or "") if instelling else ""
    if eigen.strip():
        if not onbekende_invulvelden(eigen):
            return eigen
        logger.warning("verzendmail_tekst_ongeldig", extra={"soort": soort, "deel": deel})
    return STANDAARD[soort][deel]


def tekst_in_taal(instelling: Any | None, soort: str, deel: str, taal: str) -> tuple[str, str]:
    """(tekst, taal van die tekst) voor de mail in ``taal`` (besluit productowner 2026-11-17, 3a).

    Onze standaard staat in de mailtaal. Een eigen tekst staat in de mailtaal als er een
    geldige vertaling is (``verzendmail_instelling`` zette die al op de instantie); anders
    blijft hij NL (``nl_terugval``) en dan ook de dagwoorden: elke zin in één taal.
    """
    # audit: geen gebruikersactie - leest een instelling
    veld = f"{soort}_{deel}"
    tekst = effectieve_tekst(instelling, soort, deel)
    if (getattr(instelling, veld, "") or "").strip() == tekst.strip() and tekst.strip():
        return tekst, "nl" if veld in getattr(instelling, "nl_terugval", ()) else taal
    with translation.override(taal):
        return "\n\n".join(gettext(a) for a in _STANDAARD_ALINEAS[soort][deel]), taal


def vul_in_tekst(tekst: str, waarden: Mapping[str, str]) -> str:
    """Platte tekst (onderwerp): invulvelden vervangen, regeleindes eruit."""
    uit = tekst
    for naam in INVULVELDEN:
        uit = uit.replace("{" + naam + "}", waarden.get(naam, ""))
    return " ".join(uit.split())


def vul_in_html(tekst: str, waarden: Mapping[str, str]) -> SafeString:
    """HTML voor de mail: alles ge-escaped, daarna invullen, daarna alinea's."""
    uit = str(escape(tekst))
    for naam in INVULVELDEN:
        uit = uit.replace("{" + naam + "}", str(escape(waarden.get(naam, ""))))
    # Veilig: elke tekst van bakker en klant is hierboven ge-escaped; linebreaks voegt
    # alleen <p> en <br> toe en escapet niet opnieuw (autoescape=False).
    return mark_safe(linebreaks(uit, autoescape=False))  # noqa: S308


_AANHEF_MAX = 60


def splits_aanhef(tekst: str) -> tuple[str, str]:
    """(aanhef, rest): de eerste alinea als kop, zoals "Hoi {voornaam}," in de andere mails.

    Alleen als die alinea één korte regel is die op een komma eindigt; anders ("", tekst),
    zodat een eigen tekst zonder aanhef gewoon tekst blijft.
    """
    eerste, scheiding, rest = tekst.strip().partition("\n\n")
    eerste = eerste.strip()
    if scheiding and "\n" not in eerste and eerste.endswith(",") and len(eerste) <= _AANHEF_MAX:
        return eerste, rest.strip()
    return "", tekst


# Voorbeeld voor de instellingenkaart als de bakkerij nog geen post-bestelling heeft.
VOORBEELD_WAARDEN = {
    "voornaam": "Lotte",
    "inhoud": "2x speculaas en 1x kruidnoten",
    "verzenddag": "vandaag",
    "aankomst": "morgen",
    "bestelnummer": "PP-2026-0009",
}


#: Dag voluit per taal; DE met komma en punt (76T016).
_DAG_FORMAAT = {"de": "l, j. F"}


def _dagwoord(dag: date, vandaag: date) -> str:
    """ "vandaag", "morgen" of "op donderdag 9 oktober" in de actieve taal (76T016)."""
    if dag == vandaag:
        return pgettext("verzenddag", "vandaag")
    if dag == vandaag + timedelta(days=1):
        return pgettext("verzenddag", "morgen")
    formaat = _DAG_FORMAAT.get(translation.get_language() or "nl", "l j F")
    return pgettext("verzenddag", "op %(datum)s") % {"datum": date_format(dag, formaat)}


def _aankomstdag(verzenddag: date) -> date:
    """PostNL bezorgt normaal de dag na verzending; op zondag niet, dan maandag."""
    dag = verzenddag + timedelta(days=1)
    return dag + timedelta(days=1) if dag.weekday() == 6 else dag


def _inhoud(order: Any) -> str:
    regels = [
        f"{regel.quantity}x {regel.product.name}"
        for regel in order.lines.all()
        if regel.product is not None and not regel.product.is_shipping_fee
    ]
    if len(regels) <= 1:
        return "".join(regels) or gettext("je bestelling")
    return pgettext("opsomming", "%(reeks)s en %(laatste)s") % {
        "reeks": ", ".join(regels[:-1]),
        "laatste": regels[-1],
    }


def _voornaam(order: Any) -> str:
    """Voornaam van de besteller (de mail gaat naar die), net als de andere klantmails;
    niet de verzendnaam, want het pakket kan voor iemand anders zijn."""
    naam = order.customer.name if order.customer_id else ""
    return (naam or order.shipping_name or "").split(" ")[0] or pgettext(
        "aanhef zonder naam", "daar"
    )


def _verzend_en_aankomst(
    order: Any, vandaag: date, *, al_verzonden: bool = False
) -> tuple[date, date]:
    """(verzenddag, verwachte aankomstdag); de basis van de dagwoorden en de dagkoppen."""
    verzenddag = vandaag if al_verzonden else max(order.delivery_date or vandaag, vandaag)
    return verzenddag, _aankomstdag(verzenddag)


def dagkoppen(order: Any) -> tuple[str, str]:
    """Koppen "Verzonden" en "Verwacht bij je" van de ingepakt-mail, in de actieve taal."""
    # audit: geen gebruikersactie - rekent waarden voor een mail
    vandaag = timezone.localdate()
    verzenddag, aankomst = _verzend_en_aankomst(order, vandaag)
    return _dagkop(verzenddag, vandaag), _dagkop(aankomst, vandaag)


def _dagkop(dag: date, vandaag: date) -> str:
    """ "Vandaag", "Morgen" of "Vrijdag 9 oktober" in de actieve taal (76T017)."""
    if dag == vandaag:
        return pgettext("verzenddag kop", "Vandaag")
    if dag == vandaag + timedelta(days=1):
        return pgettext("verzenddag kop", "Morgen")
    tekst = date_format(dag, _DAG_FORMAAT.get(translation.get_language() or "nl", "l j F"))
    return tekst[:1].upper() + tekst[1:]


def mail_waarden(
    order: Any, vandaag: date | None = None, *, al_verzonden: bool = False, taal: str = "nl"
) -> dict[str, str]:
    """De invulvelden voor deze bestelling. ``aankomst`` is een verwachting, geen belofte.

    ``taal``: taal van de dagwoorden; NL voor de instellingenkaart en voor een eigen tekst
    zonder vertaling (76T016).

    ``al_verzonden``: de onderweg-mail gaat uit op de dag van verzenden, dus de aankomst
    rekent vanaf vandaag en niet vanaf de geplande verzenddag (die kan later liggen).

    Leest de orderregels (``prefetch_related("lines__product")`` voorkomt een query per regel).
    """
    # audit: geen gebruikersactie - rekent waarden voor een mail of voorbeeld
    vandaag = vandaag or timezone.localdate()
    verzenddag, _ = _verzend_en_aankomst(order, vandaag, al_verzonden=al_verzonden)
    with translation.override(taal):
        return {
            "voornaam": _voornaam(order),
            "inhoud": _inhoud(order),
            "verzenddag": _dagwoord(verzenddag, vandaag),
            "aankomst": _dagwoord(_aankomstdag(verzenddag), vandaag),
            "bestelnummer": order.order_number or str(order.pk),
        }
