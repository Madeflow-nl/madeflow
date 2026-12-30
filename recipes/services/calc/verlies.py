"""De verliesfactor en de verwachte opbrengst, op één plek (R7b).

Verlies is een percentage van het deeg (besluit productowner 10 dec 2026, "2a"): van 667 g deeg met 10 %
bakverlies blijft 600 g over. Dus deeg = opbrengst x verliesfactor, met
verliesfactor = 1 / ((1 - productieverlies%) x (1 - bakverlies%)). 600 g met 10 % weegt 666,67 g
deeg af; met 15 % productieverlies 705,88 g. Tot 10 dec 2026 was het (1 + p) x (1 + b): 660 g bij
10 %, te weinig deeg voor 600 g. De opbrengst is de inverse: deeg / verliesfactor. Zuiver: geen
database, geen afronding.
"""

from __future__ import annotations

from decimal import Decimal

_D1 = Decimal("1")
_D100 = Decimal("100")


def verliesfactor(productieverlies: Decimal, bakverlies: Decimal) -> Decimal:
    """1 / ((1 - productieverlies / 100) x (1 - bakverlies / 100)), exact (zonder afronding).

    Raises:
        ValueError: een verlies van 100 % of meer (er blijft niets over, deling door nul). De
            invoercontrole (``pas_toe`` G6, het instellingenformulier) laat dat niet toe.
    """
    if Decimal(productieverlies) >= _D100 or Decimal(bakverlies) >= _D100:
        raise ValueError(
            f"Verlies van 100 % of meer (productie {productieverlies}, bak {bakverlies}); "
            "er blijft geen deeg over."
        )
    return _D1 / ((_D1 - Decimal(productieverlies) / _D100) * (_D1 - Decimal(bakverlies) / _D100))


def opbrengst(doel: Decimal, productieverlies: Decimal, bakverlies: Decimal) -> Decimal:
    """Wat er van *doel* gram deeg overblijft na productie- en bakverlies: doel / verliesfactor.

    Raises:
        ValueError: zoals ``verliesfactor`` (verlies van 100 % of meer).
    """
    return Decimal(doel) / verliesfactor(productieverlies, bakverlies)
