"""Eigen deurbeleid: CSRF-trust alleen voor geverifieerde klant-domeinen.

Met ``ALLOWED_HOSTS=["*"]`` in prod (deploy.py) zou Django's ingebouwde
same-origin-CSRF-pass elke geroute host vertrouwen: ``request.get_host()`` gooit
dan nooit ``DisallowedHost``, dus de "origin == scheme://get_host()"-tak slaagt
voor iedere host. Deze subclass beperkt die auto-pass tot hosts die
``is_csrf_trusted_host`` goedkeurt (statische allowlist + geverifieerde
tenant-domeinen). Onbevestigde/onbekende hosts vallen terug op Django's
expliciete ``CSRF_TRUSTED_ORIGINS``-check (fail-closed).

Afgestemd op Django 5.2's ``CsrfViewMiddleware`` (``_origin_verified`` /
``_check_referer``); de security-tests in ``test_csrf_deurbeleid`` borgen het
gedrag, zodat een Django-upgrade die de interne vorm wijzigt luid faalt.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from django.http import HttpRequest
from django.middleware.csrf import (
    REASON_BAD_REFERER,
    REASON_INSECURE_REFERER,
    REASON_MALFORMED_REFERER,
    REASON_NO_REFERER,
    CsrfViewMiddleware,
    RejectRequest,
)
from django.utils.http import is_same_domain

from core.services.host_trust import is_csrf_trusted_host


class VerifiedHostCsrfMiddleware(CsrfViewMiddleware):
    """CSRF-middleware die de host-gebaseerde auto-pass beperkt tot vertrouwde hosts."""

    def _origin_verified(self, request: HttpRequest) -> bool:
        # _origin_verified/_check_referer bestaan wel op CsrfViewMiddleware (Django 5.2)
        # maar niet in de django-stubs; vandaar de type: ignore[misc] op de super()-calls.
        request_origin = request.META["HTTP_ORIGIN"]
        scheme = "https" if request.is_secure() else "http"
        good_origin = f"{scheme}://{request.get_host()}"
        if request_origin == good_origin:
            # Same-origin: alleen vertrouwen als de host echt van ons is (statische
            # allowlist) of een geverifieerd tenant-domein. Anders geen auto-pass.
            return is_csrf_trusted_host(request.get_host())
        # Cross-origin: onveranderd via Django (expliciete CSRF_TRUSTED_ORIGINS).
        return bool(super()._origin_verified(request))  # type: ignore[misc]

    def _check_referer(self, request: HttpRequest) -> None:
        # Vertrouwde host: Django's normale referer-check (incl. host-fallback).
        if is_csrf_trusted_host(request.get_host()):
            super()._check_referer(request)  # type: ignore[misc]
            return

        # Niet-vertrouwde host: dezelfde vorm-checks, maar zonder de
        # get_host()-fallback. Alleen een expliciete CSRF_TRUSTED_ORIGINS-match telt.
        referer = request.META.get("HTTP_REFERER")
        if referer is None:
            raise RejectRequest(REASON_NO_REFERER)
        try:
            parsed = urlsplit(referer)
        except ValueError as exc:
            raise RejectRequest(REASON_MALFORMED_REFERER) from exc
        if "" in (parsed.scheme, parsed.netloc):
            raise RejectRequest(REASON_MALFORMED_REFERER)
        if parsed.scheme != "https":
            raise RejectRequest(REASON_INSECURE_REFERER)
        if any(is_same_domain(parsed.netloc, host) for host in self.csrf_trusted_origins_hosts):
            return
        raise RejectRequest(REASON_BAD_REFERER % parsed.geturl())
