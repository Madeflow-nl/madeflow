"""Dunne HTTP-laag voor de hercontrole 2FA (service: ``accounts.services.hercontrole``)."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from accounts.forms import TotpCodeForm
from accounts.services.hercontrole import bevestig, is_vers
from core.mixins import role_required
from core.models import TenantStaff


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_POST
@ratelimit(key="user", rate="5/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def hercontrole_2fa(request: HttpRequest) -> JsonResponse:
    """POST ``code``: 200 als de code klopt (5 minuten geldig), anders 400."""
    form = TotpCodeForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"ok": False, "fout": "Voer de 6-cijfercode in."}, status=400)
    if not bevestig(request, form.cleaned_data["code"]):
        return JsonResponse({"ok": False, "fout": "Deze code klopt niet."}, status=400)
    return JsonResponse({"ok": True})


def vereist_verse_2fa(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """403 tenzij de gebruiker de laatste 5 minuten de 2FA-code opnieuw gaf."""

    @wraps(view)
    def _wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not is_vers(request):
            return JsonResponse(
                {"ok": False, "fout": "Bevestig eerst met je 2FA-code.", "hercontrole": True},
                status=403,
            )
        return view(request, *args, **kwargs)

    return _wrapped
