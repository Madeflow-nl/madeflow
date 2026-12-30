"""Ritme- en periodekop van de kaart "Je vaste bestelling" in de mailtaal (78T005).

De kaart staat in bijna elke mail van een vaste bestelling. `mandate_overview` levert de
NL-labels; die blijven de waarheid voor de bevestigpagina en het bewijs van de machtiging.
Hier staan ze in de presentatietaal van de mail. In het NL (en buiten een mailrender)
komen de NL-labels ongewijzigd terug, zodat een NL-mail bytegelijk blijft.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_noop, pgettext

from notifications.email_queue.render_language import huidige_presentatietaal

#: Frequentie-labels; dezelfde msgids als de webshopkaart (61T006).
_FREQUENTIE = {
    "weekly": gettext_noop("Wekelijks"),
    "biweekly": gettext_noop("Tweewekelijks"),
    "monthly": gettext_noop("Maandelijks"),
    "specific_weekdays": gettext_noop("Op specifieke weekdagen"),
    "custom_interval": gettext_noop("Op vast interval"),
}

#: Hoe het bedrag heet, per frequentie (zelfde keuze als `mandate_overview._PERIOD_LABELS`).
_PERIODE = {
    "weekly": gettext_noop("Per week"),
    "monthly": gettext_noop("Per maand"),
}
_PER_KEER = gettext_noop("Per keer")

#: Een maandag; plus 0..6 dagen geeft de weekdagnaam in de actieve taal.
_MAANDAG = date(2024, 1, 1)


def _dagnamen(dagen: tuple[int, ...]) -> str:
    namen = [str(date_format(_MAANDAG + timedelta(days=d), "l")) for d in dagen]
    if len(namen) == 1:
        return namen[0]
    return pgettext("opsomming", "%(reeks)s en %(laatste)s") % {
        "reeks": ", ".join(namen[:-1]),
        "laatste": namen[-1],
    }


def ritme_kop(overview: Any) -> str:
    """ "Elke vrijdag" of "Wekelijks" in de mailtaal; NL is `overview.ritme_label`."""
    taal = huidige_presentatietaal()
    frequentie = getattr(overview, "frequency", "")
    if taal == "nl" or not frequentie or not overview.ritme_label:
        return str(overview.ritme_label)
    with translation.override(taal):
        dagen = getattr(overview, "weekdagen", ())
        if dagen:
            return gettext("Elke %(dagen)s") % {"dagen": _dagnamen(dagen)}
        label = _FREQUENTIE.get(frequentie)
        return gettext(label) if label else str(overview.ritme_label)


def ritme_zin(overview: Any) -> str:
    """Het ritme midden in een zin ("elke vrijdag", "every Friday") in de mailtaal (78T008).

    NL is `overview.ritme_label` in kleine letters, zoals de templates met `|lower` deden;
    in andere talen alleen de eerste letter klein, zodat dagnamen hun hoofdletter houden.
    """
    if huidige_presentatietaal() == "nl":
        return str(overview.ritme_label).lower()
    kop = ritme_kop(overview)
    return kop[:1].lower() + kop[1:]


#: Datum voluit met jaar per taal (78T008); NL blijft `format_date_nl`.
_DATUM_VOLUIT = {"en": "l j F Y", "de": "l, j. F Y", "fr": "l j F Y"}


def datum_voluit(dag: date) -> str:
    """ "vrijdag 4 september 2026" in de mailtaal; NL exact `format_date_nl`."""
    from recurring_orders.services.mandate_overview import format_date_nl

    taal = huidige_presentatietaal()
    formaat = _DATUM_VOLUIT.get(taal)
    if formaat is None:
        return str(format_date_nl(dag))
    with translation.override(taal):
        return str(date_format(dag, formaat))


def periode_kop(overview: Any) -> str:
    """ "Per week", "Per maand" of "Per keer" in de mailtaal; NL is `overview.period_label`."""
    taal = huidige_presentatietaal()
    frequentie = getattr(overview, "frequency", "")
    if taal == "nl" or not frequentie:
        return str(overview.period_label)
    with translation.override(taal):
        return gettext(_PERIODE.get(frequentie, _PER_KEER))
