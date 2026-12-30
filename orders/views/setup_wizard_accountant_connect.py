"""De boekhouder koppelt het pakket met zijn code (PLAN_BOEKHOUDWIZARD V6c).

Openbaar zoals de boekhouderpagina: geen sessie, alleen de code. Starten zet een cookie met een
willekeurige waarde, alleen op het pad van de boekhouder, HttpOnly, en Lax zodat hij meegaat met de
terugkeer van het pakket. Afronden kan alleen in die browser en één keer; daarna is de cookie weg.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from core.forms import OAuthFinishForm
from orders.forms_setup_wizard import AccountantChoiceForm
from orders.services.accounting_oauth import AccountingOAuthNotConfiguredError
from orders.services.setup_wizard.accountant_connect import (
    CHOICE_SECONDS,
    COOKIE_NAME,
    COOKIE_PATH,
    COOKIE_SECONDS,
    ConnectRefused,
    choose,
    finish,
    pending_choices,
    start,
)
from orders.services.setup_wizard.invite import ACCOUNTANT_PATH, find_invite
from orders.views.setup_wizard_accountant import _dead, _private


def _failed(request: HttpRequest, tenant: object, token: str, reason: str) -> HttpResponse:
    context = {"tenant": tenant, "token": token, "reason": reason}
    page = render(request, "settings/wizard/boekhouder/connect_failed.html", context, status=400)
    return _private(page)


@require_POST
@ratelimit(key="ip", rate="10/m", block=True)  # type: ignore[untyped-decorator]
def accountant_connect_start(request: HttpRequest, token: str) -> HttpResponse:
    tenant = getattr(request, "tenant", None)
    invite = find_invite(tenant=tenant, raw_token=token)
    if tenant is None or invite is None:
        return _dead(request)
    try:
        url, cookie = start(tenant, invite, token)
    except (ConnectRefused, AccountingOAuthNotConfiguredError, PermissionDenied) as exc:
        return _failed(request, tenant, token, str(exc))
    # Geen redirect(url): de CSP (form-action 'self') weigert een 302 naar het pakket na een
    # formulier; de knop deed dan niets (proef op test 4 dec 2026). Zie snelstart_doorsturen.html.
    page = render(
        request, "settings/wizard/boekhouder/doorsturen.html", {"tenant": tenant, "url": url}
    )
    return _private(_with_cookie(page, cookie, COOKIE_SECONDS))


def _with_cookie(response: HttpResponse, cookie: str, seconds: int) -> HttpResponse:
    response.set_cookie(
        COOKIE_NAME,
        cookie,
        max_age=seconds,
        path=COOKIE_PATH,
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=True,
        samesite="Lax",
    )
    return response


@require_GET
@ratelimit(key="ip", rate="10/m", block=True)  # type: ignore[untyped-decorator]
def accountant_connect_finish(request: HttpRequest) -> HttpResponse:
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return _dead(request)
    cookie = request.COOKIES.get(COOKIE_NAME, "")
    form = OAuthFinishForm(request.GET)
    key = form.cleaned_data["k"] if form.is_valid() else ""
    try:
        done = finish(tenant, cookie, key, request)
    except ConnectRefused as exc:
        token = cookie.partition(":")[0]
        alive = find_invite(tenant=tenant, raw_token=token) is not None
        response = _failed(request, tenant, token if alive else "", str(exc))
    else:
        page = ACCOUNTANT_PATH.format(token=done.raw_token)
        if done.must_choose:
            # Dezelfde cookie blijft: alleen deze browser ziet de lijst om uit te kiezen.
            return _private(_with_cookie(redirect(page), cookie, CHOICE_SECONDS))
        response = redirect(page + "?gekoppeld=1")
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return _private(response)


@require_POST
@ratelimit(key="ip", rate="10/m", block=True)  # type: ignore[untyped-decorator]
def accountant_choose(request: HttpRequest, token: str) -> HttpResponse:
    """De boekhouder kiest de administratie (V6d), in de browser die koppelde."""
    tenant = getattr(request, "tenant", None)
    invite = find_invite(tenant=tenant, raw_token=token)
    if tenant is None or invite is None:
        return _dead(request)
    cookie = request.COOKIES.get(COOKIE_NAME, "")
    form = AccountantChoiceForm(request.POST, choices=pending_choices(invite, cookie))
    try:
        if not form.is_valid():
            raise ConnectRefused("Kies een administratie uit de lijst.")
        choose(tenant, invite, cookie, form.cleaned_data["division"], request)
    except ConnectRefused as exc:
        return _failed(request, tenant, token, str(exc))
    response = redirect(ACCOUNTANT_PATH.format(token=token) + "?gekoppeld=1")
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return _private(response)
