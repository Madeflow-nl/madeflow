from __future__ import annotations

from collections.abc import Callable

from django.contrib import messages
from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect

from accounts.utils import get_customer_account


class ShopAccountMiddleware:
    """
    Bewaakt is_active bij elke webshop-request.

    Draait ALLEEN op webshop-routes (request.urlconf == 'shop.urls').
    Backoffice-routes worden niet geraakt.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Alleen op shop-routes (urlconf is alleen gezet door TenantRoutingMiddleware)
        if getattr(request, "urlconf", None) == "shop.urls" and request.user.is_authenticated:
            account = get_customer_account(request)
            if account is not None and not account.is_active:
                logout(request)
                messages.warning(request, "Je account is gedeactiveerd.")
                return redirect("/account/login/")

        return self.get_response(request)
