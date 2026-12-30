"""Project-level views: error handlers voor de backoffice-urlconf.

`handler403` rendert de backoffice-403 (`auth/403.html`, met de volledige
backoffice-chrome). De permissie-decorators in `core/mixins.py` raisen
`PermissionDenied`; elke urlconf kiest via zijn eigen `handler403` de
bijpassende 403-pagina (backoffice hier, kassa op het kassa-subdomein).

`handler404` rendert de backoffice-404 (`auth/404.html`) voor een adres dat
niet bestaat. Alleen de backoffice-urlconf wijst ernaar: de webshop heeft zijn
eigen 404, de kassa en de landing houden de kale serverpagina.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.hostnames import is_webshop_urlconf
from core.language_profiles import get_request_staff

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse

KASSA_URLCONF = "kassa.urls"
KASSA_CSRF_MESSAGE = gettext_lazy("Je sessie is verlopen. Herlaad de kassa en probeer het opnieuw.")


def permission_denied(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """Render de backoffice-403-pagina (status 403).

    Reproduceert het gedrag dat voorheen direct in `core/mixins.py` zat:
    `tenant_name` uit `request.tenant`, `message` uit de geraisede
    `PermissionDenied` (of een nette default).
    """
    tenant = getattr(request, "tenant", None)
    message = (
        str(exception)
        if exception and str(exception)
        else _("Je hebt geen toegang tot deze pagina.")
    )
    return render(
        request,
        "auth/403.html",
        {
            "tenant_name": tenant.name if tenant else "",
            "message": message,
        },
        status=403,
    )


def page_not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """Render de backoffice-404-pagina (status 404).

    Bewust zonder context: het gevraagde pad en de `exception` (die het pad en
    de geprobeerde url-patronen kan bevatten) komen niet in de pagina.

    Bij een onbekend adres draait geen view, dus ook geen rol-decorator die
    `request.staff` zet. Zonder die regel hier zou het menu leeg blijven voor
    een ingelogde medewerker. De lookup is dezelfde als in `core/mixins.py`:
    alleen een actieve medewerker van deze bakkerij.
    """
    if getattr(request, "user", None) is not None and not hasattr(request, "staff"):
        request.staff = get_request_staff(request)  # type: ignore[attr-defined]
    return render(request, "auth/404.html", status=404)


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    """Branded CSRF-403 i.p.v. het kale Django-scherm (``CSRF_FAILURE_VIEW``).

    Menselijke taal, huisstijl: webshop-pagina voor klanten, backoffice-pagina voor
    staff, en een standalone pagina voor het landing-host (dat is bewust base.html-vrij;
    ``auth/403_csrf.html`` erft van ``base.html`` en zou daar op ontbrekende namespaces
    crashen). De kassa-host krijgt om dezelfde reden een eigen tak: JSON voor de
    kassa-API, de standalone ``kassa/403_csrf.html`` voor pagina's. Keuze op ``urlconf``. De technische ``reason`` wordt bewust niet aan de
    gebruiker getoond (geen detail-lek); een verlopen sessie/CSRF-cookie is de gangbare oorzaak.

    ``retry_url`` is het pad waar de klant vandaan kwam, zodat hij terug kan naar
    wat hij aan het doen was in plaats van naar de homepage. Webshop-formulieren
    posten naar zichzelf, dus dat is dezelfde pagina. Bewust ``request.path`` en
    niet iets uit de POST-body: dat is per definitie een lokaal pad op de eigen
    host, dus er valt niets te vervalsen. Bij een POST-only endpoint (dat kent de
    webshop er precies een, ``betaling/opnieuw/``) leidt de knop naar een 405; de
    homepage-knop hieronder blijft daarvoor het vangnet.
    """
    # Effectieve urlconf: de middleware zet ``request.urlconf`` per host (prod);
    # in tests komt de host-simulatie via ``ROOT_URLCONF``-override zonder dat attribuut.
    # De ``or``-fallback dekt beide zodat de template-keuze in prod en test gelijk loopt.
    urlconf = getattr(request, "urlconf", None) or settings.ROOT_URLCONF
    tenant = getattr(request, "tenant", None)
    if urlconf == KASSA_URLCONF:
        # Kassa: de API-calls (fetch) krijgen JSON met een string-``detail``, die de
        # kassa-JS (``_errText``) letterlijk toont i.p.v. "Netwerkfout". Pagina's krijgen
        # de standalone kassa-pagina; ``auth/403_csrf.html`` erft van ``base.html`` en
        # crashte hier op backoffice-routes die de kassa-urlconf niet kent (500).
        if request.path.startswith("/api/"):
            return JsonResponse({"detail": str(KASSA_CSRF_MESSAGE)}, status=403)
        return render(
            request,
            "kassa/403_csrf.html",
            {"tenant": tenant, "retry_url": request.path},
            status=403,
        )
    if is_webshop_urlconf(urlconf):
        template = "webshop/403_csrf.html"
    elif urlconf == "bakery_backoffice.urls_landing":
        template = "landing/403_csrf.html"
    else:
        template = "auth/403_csrf.html"
    return render(
        request,
        template,
        {"tenant_name": tenant.name if tenant else "", "retry_url": request.path},
        status=403,
    )
