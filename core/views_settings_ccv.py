"""JSON-endpoints voor de CCV-instellingen in instellingen > betalingen (CCV_7).

Alleen HTTP: het formulier toetst de vorm, de dienst
(``payments/services_ccv_settings.py``) doet het werk en weigert zelf ook. De sleutel komt
nooit terug in een antwoord.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.forms import TenantForm
from core.forms_pinterminal import CcvSleutelForm, CcvTerminalKoppelForm
from core.mixins import role_required
from core.models import TenantStaff
from payments.services_ccv_settings import (
    CcvSettingsError,
    link_ccv_terminal,
    remove_ccv_api_key,
    save_ccv_api_key,
    unlink_ccv_terminal,
)


def _first_error(form: TenantForm) -> str:
    """De eerste formulierfout als platte tekst voor het scherm."""
    for _field, errors in form.errors.items():
        if errors:
            return str(errors[0])
    return _("Validatiefout.")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def ccv_sleutel_opslaan(request: HttpRequest) -> JsonResponse:
    """Sla de CCV-sleutel op na een controle bij CCV; een geweigerde sleutel verandert niets."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = CcvSleutelForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"error": _first_error(form)}, status=400)
    try:
        settings = save_ccv_api_key(
            tenant, form.cleaned_data["api_key"], actor=request.user, request=request
        )
    except CcvSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    checked_at = settings.ccv_api_key_checked_at
    return JsonResponse({"ok": True, "checked_at": checked_at.isoformat() if checked_at else ""})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def ccv_sleutel_verwijderen(request: HttpRequest) -> JsonResponse:
    """Verwijder de CCV-sleutel; geweigerd zolang er een CCV-terminal gekoppeld is."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        remove_ccv_api_key(tenant, actor=request.user, request=request)
    except CcvSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def ccv_terminal_koppel(request: HttpRequest) -> JsonResponse:
    """Koppel een CCV-terminal met de gegevens die de eigenaar van CCV kreeg."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = CcvTerminalKoppelForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"error": _first_error(form)}, status=400)
    data = form.cleaned_data
    try:
        terminal = link_ccv_terminal(
            tenant,
            actor=request.user,
            terminal_id=data["terminal_id"],
            management_system_id=data["management_system_id"],
            label=data["label"],
            location=data["location"],
            ip=data.get("ip") or None,
            port=data.get("port"),
            request=request,
        )
    except CcvSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True, "id": terminal.pk}, status=201)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def ccv_terminal_ontkoppel(request: HttpRequest, pk: int) -> JsonResponse:
    """Ontkoppel een CCV-terminal van de eigen bakkerij; pk uit de URL."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        unlink_ccv_terminal(tenant, pk, actor=request.user, request=request)
    except CcvSettingsError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True})
