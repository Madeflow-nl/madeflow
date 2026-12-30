"""Instellingen, tab Facturatie: de redenen voor "Geen omzet" beheren.

Eén POST per reden: toevoegen, hernoemen, of aan- en uitzetten. Daarna terug naar
de tab. Zie docs/features/afrekenkeuze-bij-afronden.md.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_settlement import NoRevenueReasonForm
from orders.services import no_revenue_reasons as reasons

ANCHOR = "#geen-omzet-redenen"


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def no_revenue_reason_save(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    # Terug naar de kaart zelf, niet naar de bovenkant van de tab.
    back = redirect(reverse("core:settings_tab", kwargs={"tab": "facturatie"}) + ANCHOR)
    form = NoRevenueReasonForm(request.POST, tenant=tenant)
    if not form.is_valid():
        for err in form.non_field_errors() or [gettext("Deze reden bestaat niet (meer).")]:
            messages.error(request, str(err))
        return back

    reason = form.cleaned_data["reason"]
    if form.cleaned_data["action"] == NoRevenueReasonForm.ACTION_TOGGLE:
        reasons.set_active(reason, not reason.is_active, actor=request.user)
        messages.success(request, gettext("Reden aangepast."))
        return back
    try:
        reasons.save_reason(tenant, form.cleaned_data["name"], actor=request.user, reason=reason)
    except reasons.ReasonError:
        # Een lege naam houdt het formulier al tegen; wat overblijft is een dubbele.
        messages.error(request, gettext("Deze reden bestaat al."))
        return back
    messages.success(request, gettext("Reden opgeslagen."))
    return back
