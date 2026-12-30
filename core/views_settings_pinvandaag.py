"""JSON-endpoints voor Pin Vandaag in instellingen > betalingen: sleutel (PV_7a) en terminals (PV_7b).

Alleen HTTP: het formulier toetst de vorm, de dienst
(``payments/services_pinvandaag_settings.py``) doet het werk en weigert zelf ook. De sleutel
komt nooit terug in een antwoord.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_POST

from core.forms_pinterminal import PinVandaagSleutelForm, PinVandaagTerminalKoppelForm
from core.mixins import role_required
from core.models import TenantStaff
from core.views_settings_ccv import _first_error
from payments.services_pinvandaag_settings import (
    PinVandaagSettingsError,
    link_pinvandaag_terminal,
    remove_pinvandaag_api_key,
    save_pinvandaag_api_key,
    unlink_pinvandaag_terminal,
)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def pinvandaag_sleutel_opslaan(request: HttpRequest) -> JsonResponse:
    """Sla de sleutel op na een controle bij Pin Vandaag; een geweigerde sleutel verandert niets."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = PinVandaagSleutelForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"error": _first_error(form)}, status=400)
    try:
        settings = save_pinvandaag_api_key(
            tenant,
            form.cleaned_data["api_key"],
            terminal_id=form.cleaned_data["terminal_id"],
            actor=request.user,
            request=request,
        )
    except PinVandaagSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    checked_at = settings.pinvandaag_api_key_checked_at
    return JsonResponse({"ok": True, "checked_at": checked_at.isoformat() if checked_at else ""})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def pinvandaag_sleutel_verwijderen(request: HttpRequest) -> JsonResponse:
    """Verwijder de sleutel; geweigerd zolang er een Pin Vandaag-terminal gekoppeld is."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        remove_pinvandaag_api_key(tenant, actor=request.user, request=request)
    except PinVandaagSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def pinvandaag_terminal_koppel(request: HttpRequest) -> JsonResponse:
    """Koppel een Pin Vandaag-terminal met het terminal-ID uit PinPortal."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = PinVandaagTerminalKoppelForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"error": _first_error(form)}, status=400)
    data = form.cleaned_data
    try:
        terminal = link_pinvandaag_terminal(
            tenant,
            actor=request.user,
            terminal_id=data["terminal_id"],
            label=data["label"],
            location=data["location"],
            request=request,
        )
    except PinVandaagSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True, "id": terminal.pk}, status=201)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def pinvandaag_terminal_ontkoppel(request: HttpRequest, pk: int) -> JsonResponse:
    """Ontkoppel een Pin Vandaag-terminal van de eigen bakkerij; pk uit de URL."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        unlink_pinvandaag_terminal(tenant, pk, actor=request.user, request=request)
    except PinVandaagSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True})
