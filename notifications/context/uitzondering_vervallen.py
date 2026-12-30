"""Eén zin voor eenmalige aanpassingen die vervielen (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_15).

Gebruikt door de pauze-, sluitings- en wijzigmail: "Je eenmalige aanpassing voor za 17 okt
vervalt, want die dag is geen levering meer." Hele zin met placeholder (ADR-0010).

De zin staat in een opgegeven taal (78T003); zonder taal NL, zodat een mail die zelf nog NL
is geen vertaalde zin krijgt.
"""

from __future__ import annotations

from datetime import date

from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import ngettext, pgettext


def dag_kort(dag: date) -> str:
    """ "za 17 okt"."""
    with translation.override("nl"):
        return str(date_format(dag, "D j b"))


#: Korte dag per taal (78T003); NL gelijk aan `dag_kort`, zoals `_kort_taal` in de agenda.
_KORT_FORMAAT = {"en": "D j M", "de": "D j. M", "fr": "D j b"}


def _dag_kort_taal(dag: date) -> str:
    formaat = _KORT_FORMAAT.get(translation.get_language() or "nl")
    return str(date_format(dag, formaat)) if formaat else dag_kort(dag)


def vervallen_zin(dagen: list[str] | list[date], taal: str = "nl") -> str:
    """De zin voor de mail in `taal`, of leeg als er niets verviel. Ongeldige datums tellen niet."""
    geldig: list[date] = []
    for dag in dagen:
        try:
            geldig.append(dag if isinstance(dag, date) else date.fromisoformat(str(dag)))
        except ValueError:
            continue
    if not geldig:
        return ""
    with translation.override(taal):
        teksten = [_dag_kort_taal(d) for d in sorted(geldig)]
        lijst = teksten[0]
        if len(teksten) > 1:
            lijst = pgettext("opsomming", "%(reeks)s en %(laatste)s") % {
                "reeks": ", ".join(teksten[:-1]),
                "laatste": teksten[-1],
            }
        return ngettext(
            "Je eenmalige aanpassing voor %(dagen)s vervalt, want die dag is geen levering meer.",
            "Je eenmalige aanpassingen voor %(dagen)s vervallen, want die dagen zijn geen"
            " levering meer.",
            len(teksten),
        ) % {"dagen": lijst}
