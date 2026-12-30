"""Beheer van de losse items onder een blok: kaarten en uitklapvragen.

Eigen module naast ``views_settings_secties.py``, om dezelfde reden: elk van
die bestanden houdt één ding bij en blijft zo te overzien (ADR-0007). De acties
volgen hetzelfde patroon: form eerst, dan de wijziging, dan log_activity.
"""

from __future__ import annotations

from django.contrib import messages
from django.db.models import Max
from django.http import HttpRequest
from django.utils.translation import gettext as _

from core.models import Tenant
from core.services.activity_log import log_activity
from pages.forms import ItemActionForm, ItemCreateForm, ItemReorderForm, ItemUpdateForm
from pages.models import PageSection, PageSectionItem

VOORVOEGSEL = "item_"


def _meld_fouten(request: HttpRequest, form: object) -> None:
    for _veld, fouten in form.errors.items():  # type: ignore[attr-defined]
        for fout in fouten:
            messages.error(request, str(fout))


def _item_van_tenant(tenant: Tenant, item_id: int) -> PageSectionItem | None:
    """Haal een item op binnen deze bakkerij.

    Waarheids-contract: None als het item niet bestaat of bij een andere
    bakkerij hoort. Zonder die scoping kan een tenant met een gegokt id de
    kaarten van een andere bakkerij bewerken.
    """
    item: PageSectionItem | None = (
        PageSectionItem.objects.for_tenant(tenant).filter(pk=item_id).first()
    )
    return item


def handle_item_actie(request: HttpRequest, tenant: Tenant, action: str) -> str | None:
    """Voer een item-actie uit. Geeft "handled" terug als de actie van ons was."""
    if action == "item_create":
        return _aanmaken(request, tenant)
    if action == "item_update":
        return _bijwerken(request, tenant)
    if action == "item_delete":
        return _verwijderen(request, tenant)
    if action == "item_reorder":
        return _verplaatsen(request, tenant)
    return None


def _aanmaken(request: HttpRequest, tenant: Tenant) -> str:
    form = ItemCreateForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    sectie = (
        PageSection.objects.for_tenant(tenant).filter(pk=form.cleaned_data["section_id"]).first()
    )
    if sectie is None:
        messages.error(request, _("Dat blok bestaat niet."))
        return "handled"

    hoogste = sectie.items.aggregate(Max("order")).get("order__max")
    item = PageSectionItem.objects.create(
        tenant=tenant,
        section=sectie,
        title=form.cleaned_data["title"],
        order=(hoogste or 0) + 1,
    )
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_updated",
        target_type="page_section_item",
        target_id=item.pk,
        target_label=f"Toegevoegd aan {sectie.get_section_type_display()}: {item.title}",
        request=request,
    )
    messages.success(request, _('"%(titel)s" toegevoegd.') % {"titel": item.title})
    return "handled"


def _bijwerken(request: HttpRequest, tenant: Tenant) -> str:
    form = ItemUpdateForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    d = form.cleaned_data
    item = _item_van_tenant(tenant, d["item_id"])
    if item is None:
        messages.error(request, _("Dat item bestaat niet."))
        return "handled"

    item.title = d["title"]
    item.body = d["body"]
    item.link_url = d["link_url"]
    item.link_text = d["link_text"]
    item.save()

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_updated",
        target_type="page_section_item",
        target_id=item.pk,
        target_label=item.title,
        request=request,
    )
    messages.success(request, _("Opgeslagen."))
    return "handled"


def _verwijderen(request: HttpRequest, tenant: Tenant) -> str:
    form = ItemActionForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    item = _item_van_tenant(tenant, form.cleaned_data["item_id"])
    if item is None:
        messages.error(request, _("Dat item bestaat niet."))
        return "handled"

    label, item_id = item.title, item.pk
    item.delete()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="page_section_updated",
        target_type="page_section_item",
        target_id=item_id,
        target_label=f"Verwijderd: {label}",
        request=request,
    )
    messages.success(request, _("Verwijderd."))
    return "handled"


def _verplaatsen(request: HttpRequest, tenant: Tenant) -> str:
    form = ItemReorderForm(request.POST, tenant=tenant)
    if not form.is_valid():
        _meld_fouten(request, form)
        return "handled"

    item = _item_van_tenant(tenant, form.cleaned_data["item_id"])
    if item is None:
        messages.error(request, _("Dat item bestaat niet."))
        return "handled"

    omhoog = form.cleaned_data["direction"] == "up"
    buren = PageSectionItem.objects.for_tenant(tenant).filter(section=item.section)
    buur = (
        buren.filter(order__lt=item.order).order_by("-order", "-pk").first()
        if omhoog
        else buren.filter(order__gt=item.order).order_by("order", "pk").first()
    )
    if buur is None:
        # Al boven- of onderaan: geen melding, dat is geen fout.
        return "handled"

    item.order, buur.order = buur.order, item.order
    item.save(update_fields=["order", "updated_at"])
    buur.save(update_fields=["order", "updated_at"])
    return "handled"
