"""Sessie-CSRF met hetzelfde geverifieerde-hostbeleid als Django-formulieren."""

from typing import NoReturn

from django.http import HttpRequest, HttpResponse
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request

from core.middleware_csrf import VerifiedHostCsrfMiddleware


class _VerifiedHostCsrfCheck(VerifiedHostCsrfMiddleware):
    def _reject(self, request: HttpRequest, reason: str) -> NoReturn:
        raise PermissionDenied(
            "Je beveiligingscontrole is verlopen. Vernieuw de pagina en probeer opnieuw."
        )


class VerifiedHostSessionAuthentication(SessionAuthentication):  # type: ignore[misc]
    """Gasten blijven publiek; geauthenticeerde sessies vereisen geldige CSRF."""

    def enforce_csrf(self, request: Request) -> None:
        check = _VerifiedHostCsrfCheck(lambda req: HttpResponse())
        http_request = request._request
        check.process_request(http_request)
        check.process_view(http_request, lambda req: HttpResponse(), (), {})
