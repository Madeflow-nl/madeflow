"""Verouderde authenticatie verwijderen vóór OTP en applicatierechtencontroles."""

from __future__ import annotations

from collections.abc import Callable

from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse

from accounts.services.session_security import (
    forget_request_user,
    session_is_current,
    tenant_session_is_current,
)
from kassa.services.device_trust import bound_session_is_current


class SessionSecurityMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.user.is_authenticated and (
            not session_is_current(request, request.user) or not bound_session_is_current(request)
        ):
            logout(request)
            forget_request_user(request)
        elif request.user.is_authenticated and not tenant_session_is_current(request, request.user):
            forget_request_user(request)
        return self.get_response(request)
