"""Namen van de 14 EU-allergenen in de taal van het scherm.

``core.constants.EU_ALLERGEN_LABELS`` blijft Nederlands (de bron en de msgid). Schermen van de
webshop en de backoffice vertalen bij het tonen met ``allergeen_label``. Etiketten, PDF's,
prints, exports, mails en alles wat wordt bewaard gebruiken de constante zelf: die blijft
Nederlands, ook binnen een verzoek met een andere actieve taal.

De zoektermen in ``EU_ALLERGEN_HINTS`` zijn Nederlandse trefwoorden waarmee ingrediëntteksten
worden herkend. Ze worden nergens getoond en horen dus niet bij deze vertaling.
"""

from __future__ import annotations

from collections.abc import Iterable

from django.utils.translation import gettext

from core.constants import EU_ALLERGEN_LABELS


def allergeen_label(code: str) -> str:
    """Naam van één allergeen in de actieve taal; een onbekende code komt ongewijzigd terug."""
    label = EU_ALLERGEN_LABELS.get(code)
    if label is None:
        return code
    return gettext(label)


def allergeen_labels(codes: Iterable[str]) -> list[str]:
    """Namen in de actieve taal, in dezelfde volgorde; onbekende codes vallen weg."""
    return [allergeen_label(code) for code in codes if code in EU_ALLERGEN_LABELS]
