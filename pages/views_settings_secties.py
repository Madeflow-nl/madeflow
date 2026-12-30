"""Beheer van de blokken op een pagina, in het Pagina's-tabblad.

Apart van ``views_settings.py``: die doet de pagina's zelf en zit al tegen de
grens van wat één bestand mag zijn (ADR-0007). De acties hier volgen hetzelfde
patroon: form eerst, dan de wijziging, dan log_activity, dan een melding.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.http import HttpRequest
from django.utils.translation import gettext as _

from core.models import Tenant
from core.services.activity_log import log_activity
from pages.forms import (
    SectieActionForm,
    SectieCreateForm,
    SectieReorderForm,
    SectieUpdateForm,
)
from pages.models import Page, PageSection
from pages.section_labels import agenda_blok_mag, section_type_label

# Acties die deze module afhandelt. De tab-view geeft alles met dit voorvoegsel
# hier naartoe.
VOORVOEGSEL = "sectie_"


def _meld_fouten(request: HttpRequest, form: object) -> None:
    for _veld, fouten in form.errors.items():  # type: ignore[attr-defined]
        for fout in fouten:
            messages.error(request, str(fout))


def _blok_van_tenant(tenant: Tenant, section_id: int) -> PageSection | None:
    """Haal een blok op binnen deze bakkerij.

    Waarheids-contract: geeft None als het blok niet bestaat of bij een andere
    bakkerij hoort. Zonder die scoping kan een tenant met een gegokt id de
    blokken van een andere bakkerij bewerken.
    """
    blok: PageSection | None = PageSection.objects.for_tenant(tenant).filter(pk=section_id).first()
    return blok


def handle_sectie_actie(request: HttpRequest, tenant: Tenant, action: str) -> str | None:
    """Voer een blok-actie uit. Geeft "handled" terug als de actie van ons was."""
    if action == "sectie_create":
        return _aanmaken(request, tenant)
    if action == "sectie_update":
        return _bijwerken(request, tenant)
    if action == "sectie_delete":
        return _verwijderen(request, tenant)
    if action == "sectie_toggle":
        return _aan_of_uit(request, tenant)
    if action == "sectie_reorder":
        return _verplaatsen(request, tenant)
    return None


def _aanmaken(request: HttpRequest, tenant: Tenant) -> str:
    form = SectieCreateForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    if form.cleaned_data["section_type"] == PageSection.TYPE_AGENDA and not agenda_blok_mag(tenant):
        # De keuzelijst biedt dit blok niet aan; alleen een nagemaakt verzoek komt hier.
        return "handled"

    page = Page.objects.filter(tenant=tenant, pk=form.cleaned_data["page_id"]).first()
    if page is None:
        messages.error(request, _("Die pagina bestaat niet."))
        return "handled"

    hoogste = (
        PageSection.objects.for_tenant(tenant)
        .filter(page=page)
        .aggregate(Max("order"))
        .get("order__max")
    )
    blok = PageSection.objects.create(
        tenant=tenant,
        page=page,
        section_type=form.cleaned_data["section_type"],
        order=(hoogste or 0) + 1,
    )
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_created",
        target_type="page_section",
        target_id=blok.pk,
        target_label=f"{blok.get_section_type_display()} op {page.title}",
        request=request,
    )
    messages.success(
        request,
        _("Blok '%(soort)s' toegevoegd.") % {"soort": section_type_label(blok.section_type)},
    )
    return "handled"


def _bijwerken(request: HttpRequest, tenant: Tenant) -> str:
    form = SectieUpdateForm(request.POST, request.FILES, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    d = form.cleaned_data
    blok = _blok_van_tenant(tenant, d["section_id"])
    if blok is None:
        messages.error(request, _("Dat blok bestaat niet."))
        return "handled"

    blok.kicker = d["kicker"]
    blok.heading = d["heading"]
    blok.body = d["body"]
    blok.image_alt = d["image_alt"]
    blok.link_url = d["link_url"]
    blok.link_text = d["link_text"]
    if d["clear_image"]:
        blok.image = None
    elif d["image"]:
        blok.image = d["image"]
    if blok.heeft_portret:
        _portret_veld(blok, d)
    if blok.section_type == PageSection.TYPE_WELKOM:
        _welkom_velden(blok, d)
    try:
        blok.clean()
    except ValidationError as fout:
        for tekst in fout.messages:
            messages.error(request, tekst)
        return "handled"
    blok.save()

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_updated",
        target_type="page_section",
        target_id=blok.pk,
        target_label=f"{blok.get_section_type_display()} op {blok.page.title}",
        request=request,
    )
    messages.success(request, _("Blok opgeslagen."))
    return "handled"


def _portret_veld(blok: PageSection, d: dict[str, Any]) -> None:
    """Het portret overnemen: bij het welkomblok en bij de producten."""
    if d["clear_portret"]:
        blok.portret = None
    elif d["portret"]:
        blok.portret = d["portret"]


def _welkom_velden(blok: PageSection, d: dict[str, Any]) -> None:
    """Filmpje en ondertekening van het welkomblok overnemen."""
    blok.ondertekening = d["ondertekening"]
    if d["clear_video"]:
        blok.video = None
    elif d["video"]:
        blok.video = d["video"]


def _verwijderen(request: HttpRequest, tenant: Tenant) -> str:
    form = SectieActionForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    blok = _blok_van_tenant(tenant, form.cleaned_data["section_id"])
    if blok is None:
        messages.error(request, _("Dat blok bestaat niet."))
        return "handled"

    label = f"{blok.get_section_type_display()} op {blok.page.title}"
    blok_id = blok.pk
    blok.delete()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_deleted",
        target_type="page_section",
        target_id=blok_id,
        target_label=label,
        request=request,
    )
    messages.success(request, _("Blok verwijderd."))
    return "handled"


def _aan_of_uit(request: HttpRequest, tenant: Tenant) -> str:
    form = SectieActionForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    blok = _blok_van_tenant(tenant, form.cleaned_data["section_id"])
    if blok is None:
        messages.error(request, _("Dat blok bestaat niet."))
        return "handled"

    blok.is_active = not blok.is_active
    blok.save(update_fields=["is_active", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_updated",
        target_type="page_section",
        target_id=blok.pk,
        target_label=f"{blok.get_section_type_display()}: {'aan' if blok.is_active else 'uit'}",
        request=request,
    )
    messages.success(
        request, _("Blok staat nu aan.") if blok.is_active else _("Blok staat nu uit.")
    )
    return "handled"


def _verplaatsen(request: HttpRequest, tenant: Tenant) -> str:
    form = SectieReorderForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    blok = _blok_van_tenant(tenant, form.cleaned_data["section_id"])
    if blok is None:
        messages.error(request, _("Dat blok bestaat niet."))
        return "handled"

    omhoog = form.cleaned_data["direction"] == "up"
    buren = PageSection.objects.for_tenant(tenant).filter(page=blok.page)
    buur = (
        buren.filter(order__lt=blok.order).order_by("-order", "-pk").first()
        if omhoog
        else buren.filter(order__gt=blok.order).order_by("order", "pk").first()
    )
    if buur is None:
        # Al boven- of onderaan: geen melding, dat is geen fout.
        return "handled"

    blok.order, buur.order = buur.order, blok.order
    blok.save(update_fields=["order", "updated_at"])
    buur.save(update_fields=["order", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_updated",
        target_type="page_section",
        target_id=blok.pk,
        target_label=f"Volgorde gewijzigd op {blok.page.title}",
        request=request,
    )
    return "handled"
