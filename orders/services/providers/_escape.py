"""Veilige escaping van vrije waarden in provider-queries (single source of truth).

Vrije klantwaarden (vooral e-mail) gaan mee in OData-`$filter`-expressies (Exact,
SnelStart) of als query-parameter (Moneybird) richting externe boekhoud-API's. Zonder
escaping kan een `'`, `&` of spatie de query breken of een extra filter injecteren.
Elke provider gebruikt de bij zijn API passende functie; dit is de enige plek waar de
escaping leeft.
"""

from __future__ import annotations

import urllib.parse


def odata_literal(value: str) -> str:
    """Geef ``value`` als veilige OData-stringliteral, inclusief omringende quotes.

    Volgens OData-conventie wordt een single quote verdubbeld (`'` -> `''`) zodat de
    waarde één literal blijft en een `$filter`-expressie niet kan worden uitgebreid.
    De caller bouwt dus ``f"Email eq {odata_literal(email)}"`` (geen eigen quotes meer)
    en URL-encodet de hele expressie nog met :func:`query_param` voordat die in een URL
    gaat.
    """
    return "'" + value.replace("'", "''") + "'"


def query_param(value: str) -> str:
    """URL-encode ``value`` voor veilig gebruik in een URL-query.

    Alles buiten de unreserved tekens wordt ge-encodeerd (`safe=""`), zodat `&`,
    spaties, `'` of `?` geen extra parameters of padsegmenten kunnen injecteren.
    """
    return urllib.parse.quote(value, safe="")
