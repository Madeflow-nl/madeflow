"""Vaste mailteksten in de presentatietaal van de mail (tekstbatch 73T001).

Een mail rendert in de vastgelegde taal van het event (`presentatietaal`, COMMIT_68/82).
Daarbuiten is die taal NL, ook als het request of de medewerker in een andere taal werkt.
`{% mailtaal %}...{% endmailtaal %}` zet precies die taal voor de vaste teksten erbinnen,
zodat een taal van een bezoeker of medewerker nooit in een klantmail doorlekt.
`{% mail_lang %}` geeft dezelfde taal voor het `lang`-attribuut.

Gebruik:
    {% load i18n mail_taal %}
    <html lang="{% mail_lang %}">
    {% mailtaal %}{% translate "Afmelden" %}{% endmailtaal %}
"""

from __future__ import annotations

import re
from typing import Any

from django import template
from django.template.base import Parser, Token
from django.utils import translation
from django.utils.html import conditional_escape
from django.utils.safestring import SafeString, mark_safe

from notifications.email_queue.render_language import huidige_presentatietaal

register = template.Library()


#: Duizendtalscheiding per taal, gelijk aan de webshopfilter `bedrag` (46C002); NL zonder.
_DUIZENDTAL = {"en": ",", "de": ".", "fr": "\u00a0"}


def mail_bedrag(tekst: str, nl_voor: str = "€") -> str:
    """Opgemaakt bedrag ("12,50" uit `_format_price`) met euroteken in de mailtaal (77T005).

    Besluit 2026-11-09 (46C002): EN "€12.50", DE en FR "12,50 €" met harde spatie.
    NL houdt per plek zijn bestaande vorm via `nl_voor` ("€" of "€" plus spatie). Alleen
    weergave; buiten een mailrender met vastgelegde taal altijd NL.
    """
    taal = huidige_presentatietaal()
    if taal not in _DUIZENDTAL:
        return f"{nl_voor}{tekst}"
    deel = re.fullmatch(r"(-?)(\d+)([.,]\d\d)", tekst)
    if deel:  # duizendtallen zoals de webshop (46C002): 1,234.50 / 1.234,50 / 1 234,50
        tekst = deel[1] + f"{int(deel[2]):,}".replace(",", _DUIZENDTAL[taal]) + deel[3]
    return f"€{tekst}" if taal == "en" else f"{tekst}\u00a0€"


def mail_getal(tekst: str) -> str:
    """Bedrag zonder valutateken ("10.83", na "EUR") in de getalnotatie van de mailtaal (76T023).

    EN "1,234.50", DE "1.234,50", FR "1 234,50" (harde spatie), zoals `mail_bedrag`. NL
    "1234,50": komma, geen duizendtalscheiding zoals `mail_bedrag` (besluit productowner 2026-11-18,
    2a; 76T024). Buiten een mailrender met vastgelegde taal geldt NL.
    """
    taal = huidige_presentatietaal()
    deel = re.fullmatch(r"(-?)(\d+)[.,](\d\d)", tekst)
    if not deel:
        return tekst
    if taal not in _DUIZENDTAL:
        return f"{deel[1]}{int(deel[2])},{deel[3]}"
    heel = f"{int(deel[2]):,}".replace(",", _DUIZENDTAL[taal])
    return f"{deel[1]}{heel}{'.' if taal == 'en' else ','}{deel[3]}"


@register.filter
def mailgetal(tekst: Any) -> SafeString:
    """Filter op `mail_getal`, ge-escaped."""
    return mark_safe(mail_getal(str(conditional_escape(str(tekst)))))  # noqa: S308 - ge-escaped


#: NL-vorm per plek, byte-gelijk aan wat de templates al schreven.
_NL_VORM = {
    "": "€",
    "entiteit": "&euro;",
    "spatie": "&euro;&nbsp;",
    "euro_spatie": "&euro; ",
    "teken_spatie": "€ ",  # platte tekst (76T011)
}


@register.filter
def mailbedrag(tekst: Any, vorm: str = "") -> SafeString:
    """Filter op `mail_bedrag`, ge-escaped. `vorm` bepaalt alleen de NL-schrijfwijze:
    "" ("€12,50"), "entiteit" ("&euro;12,50"), "spatie" ("&euro;&nbsp;6,25"),
    "euro_spatie" ("&euro; 6,25") of "teken_spatie" ("€ 6,25")."""
    veilig = str(conditional_escape(str(tekst)))
    return mark_safe(mail_bedrag(veilig, _NL_VORM.get(vorm, "€")))  # noqa: S308 - tekst ge-escaped


@register.simple_tag
def mail_lang() -> str:
    """Taalcode van deze mail: de presentatietaal, buiten een mailrender NL."""
    return huidige_presentatietaal()


class MailTaalNode(template.Node):
    def __init__(self, nodelist: template.NodeList) -> None:
        self.nodelist = nodelist

    def render(self, context: Any) -> str:
        with translation.override(huidige_presentatietaal()):
            return str(self.nodelist.render(context))


@register.tag("mailtaal")
def mailtaal(parser: Parser, token: Token) -> MailTaalNode:
    """Blok dat rendert in de presentatietaal van de mail; geen argumenten."""
    if len(token.split_contents()) != 1:
        raise template.TemplateSyntaxError("mailtaal neemt geen argumenten")
    nodelist = parser.parse(("endmailtaal",))
    parser.delete_first_token()
    return MailTaalNode(nodelist)
