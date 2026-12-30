"""OAuth-callback naar de juiste installatie doorsturen (PLAN_KLANTENLAAG_SCHEIDING).

Prod en de klantenlaag draaien op één machine en delen het bij Exact, Mollie, Moneybird,
Google en LinkedIn geregistreerde callback-adres ``https://madeflow.nl/oauth/callback/...``.
Het state-nonce begint met het voorvoegsel van de installatie die de koppeling startte
(``settings.OAUTH_STATE_PREFIX``). Komt een callback binnen met het voorvoegsel van de
andere installatie, dan gaat hij met exact dezelfde query door naar hetzelfde pad op een
vaste host uit ``settings.OAUTH_DOORSTUUR_HOSTS``. Er wordt hier niets ingewisseld.

Nooit een host uit het verzoek (geen open redirect). Een state zonder bekend vreemd
voorvoegsel gaat gewoon naar de view, die hem zoals altijd valideert (400 bij onbekend).
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect

from core.forms import OAuthDoorstuurForm


def doorstuur_url(request: HttpRequest) -> str | None:
    """Het adres bij de andere installatie, of None als deze installatie het afhandelt."""
    form = OAuthDoorstuurForm(request.GET)
    state = form.cleaned_data["state"] if form.is_valid() else ""
    eigen = settings.OAUTH_STATE_PREFIX
    if eigen and state.startswith(eigen):
        return None
    for voorvoegsel, host in settings.OAUTH_DOORSTUUR_HOSTS.items():
        if state.startswith(voorvoegsel):
            query = request.META.get("QUERY_STRING", "")
            return f"https://{host}{request.path}" + (f"?{query}" if query else "")
    return None


def stuur_door_naar_installatie(
    view: Callable[..., HttpResponse],
) -> Callable[..., HttpResponse]:
    """Decorator voor de OAuth-callbacks in ``urls_landing``."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        url = doorstuur_url(request)
        if url is not None:
            return HttpResponseRedirect(url)
        return view(request, *args, **kwargs)

    return wrapper
