"""Datum met maandnaam in de notatie van de taal (fix 76T018).

Plekken schrijven hun Nederlandse formaat ("l j F", "j F Y", "l d F, H:i"). In het Duits hoort
na de weekdag een komma en na het dagnummer een punt, zonder voorloopnul: "Donnerstag, 7. Mai",
"8. Oktober 2026"; een korte dag wordt "Do 7. Mai" (zoals de agenda, 61T005). EN en FR krijgen het
dagnummer zonder voorloopnul: "Friday 8 May", "vendredi 8 mai" (fix 76T020, besluit productowner 2026-11-17).
NL houdt het formaat precies zoals het was. Alleen weergave.
"""

from __future__ import annotations

import re
from datetime import date

from django.utils.formats import date_format
from django.utils.translation import get_language


def taalformaat(formaat: str, taal: str | None = None) -> str:
    """Het NL-datumformaat zoals het in `taal` hoort (standaard de actieve taal)."""
    code = (taal or get_language() or "nl")[:2]
    if code in ("en", "fr"):
        return re.sub(r"\bd ([FMb])", r"j \1", formaat)  # dagnummer zonder voorloopnul
    if code != "de":
        return formaat
    duits = re.sub(r"^l ", "l, ", formaat)  # weekdag voluit met komma
    duits = re.sub(r"\b[jd] ([FMb])", r"j. \1", duits)  # dagnummer met punt, geen voorloopnul
    return duits.replace("j. b", "j. M")  # Duitse maandnamen met hoofdletter


def taaldatum(waarde: date, formaat: str, taal: str | None = None) -> str:
    """`date_format` met `taalformaat`; de taal van de maand- en dagnamen is de actieve taal."""
    return str(date_format(waarde, taalformaat(formaat, taal)))
