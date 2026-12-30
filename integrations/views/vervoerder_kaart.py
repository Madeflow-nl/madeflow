"""Kaart "Verzenden via MyParcel" op de tab Koppelingen (docs/features/verzendkoppeling.md).

Alleen HTTP: context opbouwen en de POST naar de service sturen. Nooit de API-key of
het webhook-token in de context.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _

from core.views_settings_base import SettingsTabView
from integrations.forms import VervoerderKoppelingForm
from integrations.services.vervoerder_koppeling import (
    actieve_koppeling,
    koppel_vervoerder,
    ontkoppel_vervoerder,
    test_vervoerder,
)
from integrations.vervoerders.base import VervoerderFout


def kaart_context(tenant: Any) -> dict[str, Any]:
    koppeling = actieve_koppeling(tenant)
    return {
        "vervoerder_gekoppeld": koppeling is not None,
        "vervoerder_naam": koppeling.get_provider_display() if koppeling else "",
        "vervoerder_laatst_getest": koppeling.laatst_getest_at if koppeling else None,
        "vervoerder_fout": koppeling.laatste_fout if koppeling else "",
        "vervoerder_form": VervoerderKoppelingForm(tenant=tenant),
    }


def verwerk_kaart_post(request: HttpRequest) -> str | None:
    tenant = request.tenant  # type: ignore[attr-defined]
    if "vervoerder_ontkoppel" in request.POST:
        ontkoppel_vervoerder(tenant=tenant, actor=request.user, request=request)
        messages.success(request, _("De vervoerder is losgekoppeld."))
        return "handled"
    if "vervoerder_test" in request.POST:
        fout = test_vervoerder(tenant=tenant, actor=request.user, request=request)
        if fout:
            messages.error(request, fout)
        else:
            messages.success(request, _("De verbinding werkt."))
        return "handled"
    form = VervoerderKoppelingForm(request.POST, tenant=tenant)
    if not form.is_valid():
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, str(err))
        return "handled"
    try:
        koppel_vervoerder(
            tenant=tenant,
            provider=form.cleaned_data["provider"],
            api_key=form.cleaned_data["api_key"],
            actor=request.user,
            request=request,
        )
    except VervoerderFout as exc:
        messages.error(request, str(exc))
        return "handled"
    messages.success(request, _("Gekoppeld. De verbinding werkt."))
    return "handled"


class KoppelingenSettingsView(SettingsTabView):
    tab_slug = "koppelingen"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        from api.views import agent_kaart
        from integrations.views import huisstijllabel_kaart

        context = kaart_context(request.tenant)  # type: ignore[attr-defined]
        if context["vervoerder_gekoppeld"]:
            context.update(huisstijllabel_kaart.kaart_context(request.tenant))  # type: ignore[attr-defined]
        if not request.tenant.is_demo:  # type: ignore[attr-defined]
            if "agent_log" in request.GET:
                return {**context, **agent_kaart.log_context(request)}
            context.update(agent_kaart.kaart_context(request))
            context["agent_kaart_zichtbaar"] = True
        return context

    def get(self, request: HttpRequest, **kwargs: Any) -> HttpResponse:
        from integrations.views import huisstijllabel_kaart

        if huisstijllabel_kaart.wil_sjabloon(request):
            return huisstijllabel_kaart.sjabloon_response()
        return super().get(request, **kwargs)

    def post(self, request: HttpRequest, **kwargs: Any) -> HttpResponse:
        from api.views import agent_kaart

        response = super().post(request, **kwargs)
        if agent_kaart.is_log_post(request):
            return redirect(
                f"{reverse('core:settings_tab', kwargs={'tab': 'koppelingen'})}?agent_log=1"
            )
        return response

    def handle_post(self, request: HttpRequest) -> str | None:
        from api.views import agent_kaart
        from integrations.views import huisstijllabel_kaart

        if huisstijllabel_kaart.is_post(request):
            return huisstijllabel_kaart.verwerk_post(request)
        if agent_kaart.is_agent_post(request):
            if request.tenant.is_demo:  # type: ignore[attr-defined]
                return "handled"
            return agent_kaart.verwerk_post(request)
        return verwerk_kaart_post(request)
