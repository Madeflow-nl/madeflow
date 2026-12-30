"""De vier regels die de klant leest voor hij een vaste bestelling aanzet.

Wat komt er terug, hoe vaak en vanaf wanneer, wat kost het per keer, en hoe kom
je er weer af. Eén bron voor vier plekken: de modal in Mijn bestellingen, de
wijzigpagina, de checkout en de bevestigingspagina. Loopt de belofte per plek
uiteen, dan weet de klant niet meer waar hij ja tegen zei.

Het bedrag komt van ``mandate_overview``, dus altijd langs hetzelfde prijs-pad
als de order-creatie. Dit bestand maakt er alleen tekst van.

Zie ``docs/features/vaste-bestelling-zelf-regelen.md`` en het beeld in
``docs/mockups/uitleg-vaste-bestelling-verplichting.html``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.utils.translation import pgettext

from recurring_orders.services.mandate_overview import (
    format_amount,
    format_date_nl,
)

if TYPE_CHECKING:
    from datetime import date

    from recurring_orders.services.mandate_overview import MandateLine, MandateOverview


@dataclass(frozen=True)
class RecurringExplain:
    """De vier regels, kant en klaar voor het scherm.

    Alles staat er als tekst in, zodat de partial geen enkele query hoeft te
    doen en geen enkel bedrag zelf opmaakt.
    """

    lines: list[MandateLine]
    ritme_label: str
    eerste_datum_tekst: str
    bedrag_tekst: str
    incl_vat: bool
    # Het bedrag zelf, voor de notatie van de paginataal (filter ``bedrag``, 61T002);
    # ``bedrag_tekst`` blijft de NL-vorm voor de mails.
    totaal: Decimal

    @property
    def regels_delen(self) -> list[dict[str, str]]:
        """Per regel de tekst en wat erna komt: "2x Desem" + " en " (Python lijmt, niet de template).

        In de template zette de formatter een spatie vóór elke komma en vóór de punt; zo
        blijft elk product apart vet zonder losse witruimte.
        """
        delen = [f"{regel.quantity}x {regel.product_name}" for regel in self.lines]
        # De punt hoort bij het laatste stuk: los in de template zet de formatter er een
        # spatie voor.
        # Het voegwoord volgt de actieve taal (61T002): de gedeelde opsommingszin met lege
        # delen geeft " en ", " and ", " und " of " et ".
        en = pgettext("opsomming", "%(reeks)s en %(laatste)s") % {"reeks": "", "laatste": ""}
        na = [", "] * max(len(delen) - 2, 0) + [en] * (len(delen) > 1) + ["."]
        return [{"tekst": tekst, "na": na[i]} for i, tekst in enumerate(delen)]


def build_recurring_explain(
    overview: MandateOverview,
    *,
    eerste_datum: date | None = None,
) -> RecurringExplain:
    """Zet een overzicht om in de vier regels zoals de klant ze leest.

    Waarheids-contract: hetzelfde bedrag als ``overview.total``, alleen anders
    opgemaakt. Zonder ``eerste_datum`` blijft de datum-zin weg in plaats van
    half af; dat gebeurt op een scherm waar de klant de startdatum zelf nog
    kiest, en op een herhaling die binnen een jaar geen haalbare afhaaldag
    heeft. Muteert niets en doet geen query.
    """
    return RecurringExplain(
        lines=overview.lines,
        ritme_label=overview.ritme_label,
        eerste_datum_tekst=format_date_nl(eerste_datum) if eerste_datum else "",
        bedrag_tekst=format_amount(overview.total),
        incl_vat=overview.incl_vat,
        totaal=overview.total,
    )
