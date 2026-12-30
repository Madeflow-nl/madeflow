"""Relatief-datum-label voor toekomstige fulfilment-datums.

Returnt korte teksten in de actieve taal voor pill-weergave op klant-account-cards
(in NL "vandaag", "morgen", "over X dagen" voor X in 2..7; tekstbatch 51T004). Lege string voor None,
verleden, of meer dan 7 dagen vooruit (dan is een absolute datum duidelijker).

De pure helper ``relative_label_text`` neemt ``today`` als expliciete parameter
voor deterministisch testen. De ``{% relative_label %}`` template-tag wrapt
de helper met ``timezone.localdate()`` als default.
"""

from __future__ import annotations

from datetime import date

from django import template
from django.utils import timezone
from django.utils.translation import ngettext, pgettext

register = template.Library()


def relative_label_text(d: date | None, today: date) -> str:
    """Pure helper: relatief-label string of "" als niet van toepassing."""
    if d is None:
        return ""
    diff_days = (d - today).days
    if diff_days == 0:
        return pgettext("kalenderdag", "vandaag")
    if diff_days == 1:
        return pgettext("kalenderdag", "morgen")
    if 2 <= diff_days <= 7:
        return ngettext("over %(aantal)s dag", "over %(aantal)s dagen", diff_days) % {
            "aantal": diff_days
        }
    return ""


@register.simple_tag
def relative_label(d: date | None, today: date | None = None) -> str:
    """Template-tag wrapper. Default ``today`` is ``timezone.localdate()``."""
    if today is None:
        today = timezone.localdate()
    return relative_label_text(d, today)
