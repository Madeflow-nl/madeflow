from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext

from announcements.forms import AnnouncementForm
from announcements.models import Announcement
from announcements.services_image import apply_announcement_image
from core.mixins import role_required
from core.models import Tenant, TenantStaff


def _cleanup_recurring_orders(tenant: Tenant, announcement: Announcement, actor: Any) -> None:
    """Ruim klaarstaande herhaal-bestellingen op als dit een sluiting is.

    Alleen bij een actieve, blokkerende mededeling: een gewone mededeling raakt
    geen bestellingen. Fail-open, dus het opslaan van de mededeling zelf faalt
    hier nooit op.
    """
    if not (announcement.is_active and announcement.blocks_orders):
        return
    from recurring_orders.services.closure_cancel import after_closure_saved

    after_closure_saved(tenant, actor=actor)


def _sync_google_closures(tenant: Tenant) -> None:
    """Zet gewijzigde sluitingen door naar Google (fail-open, no-op zonder koppeling)."""
    from core.services.google_business_sync import sync_special_hours_inline

    sync_special_hours_inline(tenant)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def mededelingen_create_view(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    form = AnnouncementForm(request.POST or None, request.FILES or None, tenant=tenant)

    if request.method == "POST" and form.is_valid():
        with transaction.atomic():  # mededeling en foto samen, of geen van beide
            announcement = form.save(commit=False)
            announcement.tenant = tenant
            announcement.created_by = request.user
            announcement.save()
            form.save_m2m()  # M2M (pickup_locations) wordt niet opgeslagen door save(commit=False)
            apply_announcement_image(
                announcement, form.cleaned_data.get("image"), form.cleaned_data["remove_image"]
            )
        _sync_google_closures(tenant)
        _cleanup_recurring_orders(tenant, announcement, request.user)
        messages.success(
            request,
            gettext("Mededeling '%(titel)s' is opgeslagen.") % {"titel": announcement.title},
        )
        return redirect("core:settings_tab", tab="mededelingen")

    return render(
        request,
        "mededelingen/form.html",
        {"form": form, "mode": "create"},
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def mededelingen_edit_view(request: HttpRequest, pk: int) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    announcement = get_object_or_404(Announcement.objects.filter(tenant=tenant), pk=pk)
    form = AnnouncementForm(
        request.POST or None, request.FILES or None, instance=announcement, tenant=tenant
    )

    if request.method == "POST" and form.is_valid():
        with transaction.atomic():  # mededeling en foto samen, of geen van beide
            form.save()
            apply_announcement_image(
                announcement, form.cleaned_data.get("image"), form.cleaned_data["remove_image"]
            )
        _sync_google_closures(tenant)
        _cleanup_recurring_orders(tenant, announcement, request.user)
        messages.success(
            request,
            gettext("Mededeling '%(titel)s' is bijgewerkt.") % {"titel": announcement.title},
        )
        return redirect("core:settings_tab", tab="mededelingen")

    return render(
        request,
        "mededelingen/form.html",
        {"form": form, "mode": "edit", "announcement": announcement},
    )
