"""Backoffice-scherm voor bio-certificaten (docs/features/winkelpaginas.md, "Keuring").

Dunne views: validatie in ``BioCertificaatForm``, verloopregel in
``sourcing.services.certificaat_verloop``.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from core.mixins import role_required, schakelaar_vereist
from core.models import TenantStaff
from core.services.activity_log import log_activity
from sourcing.forms_certificaat import BioCertificaatForm
from sourcing.models_certificaat import BioCertificaat
from sourcing.services.certificaat_verloop import (
    WAARSCHUW_DAGEN,
    meld_verlopende_certificaten,
    status_van,
    verlopende_certificaten,
)

# Volledige classnamen (class-gate): kleur uit status_van naar de badge-variant.
_BADGE = {"groen": "cert-badge-groen", "oranje": "cert-badge-oranje", "rood": "cert-badge-rood"}


def _opslaan(request: HttpRequest, form: BioCertificaatForm, actie: str) -> BioCertificaat:
    certificaat: BioCertificaat = form.save()
    log_activity(
        tenant=request.tenant,  # type: ignore[attr-defined]
        actor=request.user,
        action=actie,
        target_type="bio_certificaat",
        target_id=certificaat.pk,
        target_label=certificaat.nummer,
        changes={veld: str(form.cleaned_data.get(veld)) for veld in form.changed_data},
        request=request,
    )
    meld_verlopende_certificaten(request.tenant)  # type: ignore[attr-defined]
    return certificaat


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_http_methods(["GET", "POST"])
def certificaten_page(request: HttpRequest) -> HttpResponse:
    """Lijst van certificaten plus een formulier om er een toe te voegen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = BioCertificaatForm(request.POST or None, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        certificaat = _opslaan(request, form, "bio_certificaat_toegevoegd")
        messages.success(
            request, _("Certificaat %(nummer)s is opgeslagen.") % {"nummer": certificaat.nummer}
        )
        return redirect("sourcing:certificaten_page")
    vandaag = timezone.localdate()
    verlopend = {v.certificaat.pk: v for v in verlopende_certificaten(tenant, vandaag)}
    rijen = []
    for cert in BioCertificaat.objects.for_tenant(tenant).select_related("supplier"):
        label, kleur = status_van(cert, vandaag, verlopend.get(cert.pk))
        rijen.append({"cert": cert, "status": label, "klasse": _BADGE.get(kleur, "")})
    context = {"form": form, "rijen": rijen, "waarschuw_dagen": WAARSCHUW_DAGEN}
    return render(request, "sourcing/certificaten.html", context)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@schakelaar_vereist("organic_admin_enabled")
@require_http_methods(["GET", "POST"])
def certificaat_bewerken(request: HttpRequest, certificaat_id: int) -> HttpResponse:
    """Een bestaand certificaat wijzigen (tenant-scoped; vreemd id geeft 404)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    certificaat = get_object_or_404(BioCertificaat.objects.for_tenant(tenant), pk=certificaat_id)
    form = BioCertificaatForm(request.POST or None, instance=certificaat, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        _opslaan(request, form, "bio_certificaat_gewijzigd")
        messages.success(
            request, _("Certificaat %(nummer)s is bijgewerkt.") % {"nummer": certificaat.nummer}
        )
        return redirect("sourcing:certificaten_page")
    return render(
        request,
        "sourcing/certificaat_bewerken.html",
        {"form": form, "certificaat": certificaat},
    )
