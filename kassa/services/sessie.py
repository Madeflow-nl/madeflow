"""Kassasessie loopt mee zolang de kassa in gebruik is.

Django schuift de einddatum van een sessie alleen op als de sessie wijzigt. Een kassa
die dagenlang open staat wijzigt hem nooit, dus de sessie verliep precies 14 dagen na
de laatste pin-invoer, midden op een winkeldag (Korenschoof, 21 nov 2026).

Waarheids-contract van ``ververs_kassa_sessie``:
- Alleen op de kassa-host, voor een ingelogde gebruiker, en alleen bij echt gebruik:
  het laden van het kassascherm of een schrijvend verzoek (afrekenen, pin starten).
  De achtergrond-polls (GET) tellen niet mee; een kassa waar niemand iets doet
  verloopt dus nog steeds na de gewone termijn.
- Hooguit één keer per ``VERVERS_NA_SECONDEN``: geen sessie-schrijfactie per verzoek.
- Een sessie die bij het sluiten van de browser hoort te verdwijnen (login zonder
  "onthoud mij") blijft ongemoeid.
- De termijn zelf verandert niet: de sessie krijgt opnieuw zijn eigen looptijd
  (14 dagen na pin, 90 dagen na "onthoud mij"), geteld vanaf nu.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils import timezone

if TYPE_CHECKING:
    from django.http import HttpRequest

VERVERST_OP_KEY = "_kassa_sessie_ververst_op"
VERVERS_NA_SECONDEN = 24 * 60 * 60
_LEES_METHODES = frozenset({"GET", "HEAD", "OPTIONS"})
_KASSASCHERM_PAD = "/"


def ververs_kassa_sessie(request: HttpRequest, *, nu: float | None = None) -> bool:
    """Schuif de sessie-einddatum op bij echt kassagebruik; True als dat gebeurde."""
    # audit: geen gebruikersactie - technische verlenging van een bestaande sessie.
    if getattr(request, "urlconf", None) != "kassa.urls":
        return False
    if not request.user.is_authenticated:
        return False
    if request.method in _LEES_METHODES and request.path != _KASSASCHERM_PAD:
        return False
    if request.session.get_expire_at_browser_close():
        return False

    moment = timezone.now().timestamp() if nu is None else nu
    laatst = request.session.get(VERVERST_OP_KEY)
    if isinstance(laatst, int | float) and moment - laatst < VERVERS_NA_SECONDEN:
        return False
    # Een wijziging laat SessionMiddleware de sessie opslaan en de cookie opnieuw
    # zetten; daarmee schuiven einddatum en cookie samen op.
    request.session[VERVERST_OP_KEY] = int(moment)
    return True
