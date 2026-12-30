from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext as _

from announcements.forms import DeleteAnnouncementForm, ToggleAnnouncementForm
from announcements.models import Announcement
from core.views_settings_base import SettingsTabView


class MededelingenSettingsView(SettingsTabView):
    tab_slug = "mededelingen"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        return {
            "announcements": (
                Announcement.objects.filter(tenant=tenant)
                .prefetch_related("pickup_locations")
                .order_by("-start_date")
            ),
            "today": timezone.localdate(),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        action = request.POST.get("action", "")

        if action == "toggle":
            form = ToggleAnnouncementForm(request.POST, tenant=tenant)
            if not form.is_valid():
                messages.error(request, _("Mededeling niet gevonden."))
                return "handled"

            announcement = form.cleaned_data["pk"]
            announcement.is_active = not announcement.is_active
            announcement.save(update_fields=["is_active", "updated_at"])
            if announcement.is_active and announcement.blocks_orders:
                # Aanzetten van een sluiting ruimt de klaarstaande
                # herhaal-bestellingen in die periode op (fail-open).
                from recurring_orders.services.closure_cancel import after_closure_saved

                after_closure_saved(tenant, actor=request.user)
            if announcement.is_active:
                messages.success(request, _("Mededeling is nu actief."))
            else:
                messages.success(request, _("Mededeling is nu inactief."))
            return "handled"

        if action == "delete":
            delete_form = DeleteAnnouncementForm(request.POST, tenant=tenant)
            if not delete_form.is_valid():
                messages.error(request, _("Mededeling niet gevonden."))
                return "handled"

            announcement = delete_form.cleaned_data["pk"]
            title = announcement.title
            announcement.delete()
            messages.success(request, _("Mededeling '%(titel)s' is verwijderd.") % {"titel": title})
            return "handled"

        return None
