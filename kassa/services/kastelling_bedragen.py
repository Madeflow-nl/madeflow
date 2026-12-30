"""De ene plek waar coupures een bedrag worden.

Los van zowel de form als de rekenkern, zodat de buitendeur en de service
dezelfde optelling delen zonder dat de een de ander hoeft te importeren.
"""

from __future__ import annotations

from decimal import Decimal


def coupures_naar_euro(coupures: dict[str, int]) -> Decimal:
    """Tel een coupure-telling op tot een bedrag in euro's.

    Rekent op hele centen (de sleutels zijn centbedragen) en deelt pas aan het
    eind door honderd. Zo kan er geen afrondingsfout in sluipen, wat bij het
    oude Electron-appje met zijn JavaScript-floats wel gebeurde.
    """
    centen = sum(int(sleutel) * aantal for sleutel, aantal in coupures.items())
    return (Decimal(centen) / Decimal(100)).quantize(Decimal("0.01"))
