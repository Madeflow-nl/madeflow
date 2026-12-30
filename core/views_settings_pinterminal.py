"""JSON-endpoints voor het koppelen van Mollie-terminals in instellingen.

mollie-pinterminal COMMIT_4. Spiegelt het FAQ-API-patroon (``shop/views/faq_api.py``):
losse, expliciet-gepermissioneerde JSON-views naast de read-only tab-template (C5).
Discovery is read-only (roept ``discover_terminals``); koppelen loopt via de
``PinTerminalKoppelForm``-buitendeur; ontkoppelen is een tenant-gescopete delete.
``log_activity`` bij koppelen én ontkoppelen.
"""

from __future__ import annotations

from dataclasses import asdict

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.forms_pinterminal import PinTerminalKoppelForm
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from payments.models import MollieTerminal
from payments.services_terminal import TerminalDiscoveryError, discover_terminals


def _first_error(form: PinTerminalKoppelForm) -> str:
    """Pak de eerste form-fout als platte string voor de UI."""
    for _field, errors in form.errors.items():
        if errors:
            return str(errors[0])
    return _("Validatiefout.")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_GET
def pinterminal_discover(request: HttpRequest) -> JsonResponse:
    """Haal de Mollie-terminals van de tenant live op (knop 'Zoek mijn terminals').

    Fail-closed: geen eigen key → 400 met nette melding, Mollie-API-fout → 502.
    Slaat niets op; koppelen gebeurt los via ``pinterminal_koppel``.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        terminals = discover_terminals(tenant)
    except ImproperlyConfigured:
        return JsonResponse(
            {"error": _("Koppel eerst je eigen Mollie-sleutel om je terminals te kunnen zoeken.")},
            status=400,
        )
    except TerminalDiscoveryError:
        return JsonResponse(
            {
                "error": _(
                    "De Mollie-terminals konden niet worden opgehaald. Probeer het later opnieuw."
                )
            },
            status=502,
        )
    return JsonResponse({"terminals": [asdict(terminal) for terminal in terminals]})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def pinterminal_koppel(request: HttpRequest) -> JsonResponse:
    """Koppel een ontdekte terminal aan een locatie via de buitendeur-Form."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = PinTerminalKoppelForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"error": _first_error(form)}, status=400)

    terminal, created = form.save()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pinterminal_gekoppeld",
        target_type="mollie_terminal",
        target_id=terminal.pk,
        target_label=str(terminal),
        changes={"locatie": terminal.location.name, "terminal_id": terminal.mollie_terminal_id},
        request=request,
    )
    return JsonResponse(
        {"ok": True, "created": created, "terminal_id": terminal.mollie_terminal_id},
        status=201 if created else 200,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["DELETE", "POST"])
def pinterminal_ontkoppel(request: HttpRequest, pk: int) -> JsonResponse:
    """Verwijder een terminal-koppeling (tenant-gescoped); pk uit de URL."""
    tenant = request.tenant  # type: ignore[attr-defined]
    # Alleen Mollie-terminals: een CCV-terminal heeft zijn eigen ingang, die weigert zolang
    # er een pin op loopt (core/views_settings_ccv.py).
    terminal = (
        MollieTerminal.objects.for_tenant(tenant)
        .filter(pk=pk, provider=MollieTerminal.PROVIDER_MOLLIE)
        .first()
    )
    if terminal is None:
        return JsonResponse({"error": _("Koppeling niet gevonden.")}, status=404)

    label = str(terminal)
    terminal_id = terminal.mollie_terminal_id
    terminal.delete()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="pinterminal_ontkoppeld",
        target_type="mollie_terminal",
        target_id=pk,
        target_label=label,
        changes={"terminal_id": terminal_id},
        request=request,
    )
    return JsonResponse({"ok": True})
