"""Kaart "Huisstijllabel" op de tab Koppelingen (docs/features/verzendkoppeling.md).

Alleen HTTP: context opbouwen, de POST via ``HuisstijllabelForm`` naar ``sla_huisstijl_op`` sturen
en het sjabloon serveren. De tab zelf (``KoppelingenSettingsView``) is alleen voor eigenaren.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.utils.translation import gettext as _

from integrations.forms import HuisstijllabelForm
from integrations.models import LabelHuisstijl

POST_SLEUTEL = "huisstijllabel"
SJABLOON_SLEUTEL = "huisstijl_sjabloon"


def kaart_context(tenant: Any) -> dict[str, Any]:
    return {"huisstijl": LabelHuisstijl.objects.for_tenant(tenant).first()}


def is_post(request: HttpRequest) -> bool:
    return POST_SLEUTEL in request.POST


def verwerk_post(request: HttpRequest) -> str:
    from integrations.services.label_huisstijl import sla_huisstijl_op

    tenant = request.tenant  # type: ignore[attr-defined]
    form = HuisstijllabelForm(request.POST, request.FILES, tenant=tenant)
    if not form.is_valid():
        for fouten in form.errors.values():
            for fout in fouten:
                messages.error(request, str(fout))
        return "handled"
    try:
        sla_huisstijl_op(
            tenant=tenant,
            actor=request.user,
            aan=form.cleaned_data["aan"],
            versiering=form.cleaned_data["versiering"],
            verwijderen=form.cleaned_data["versiering_verwijderen"],
            request=request,
        )
    except ValidationError as exc:
        for fout in exc.messages:
            messages.error(request, fout)
        return "handled"
    messages.success(request, _("Het huisstijllabel is opgeslagen."))
    return "handled"


def wil_sjabloon(request: HttpRequest) -> bool:
    return SJABLOON_SLEUTEL in request.GET


def sjabloon_response() -> HttpResponse:
    from integrations.services.label_voorbeeld import sjabloon_png

    response = HttpResponse(sjabloon_png(), content_type="image/png")
    response["Content-Disposition"] = 'attachment; filename="sjabloon-huisstijllabel-a5.png"'
    return response
