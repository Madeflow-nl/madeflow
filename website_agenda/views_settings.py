"""Settings-tab 'Agenda': beheer van website-agenda-items."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView

from .forms import AgendaItemActionForm, AgendaItemForm
from .models import AgendaItem

_TEXT_FIELDS = (
    "title",
    "subtitle",
    "time_text",
    "price_text",
    "organizer",
    "summary",
    "description",
    "action_label",
    "action_url",
)


def _report_errors(request: HttpRequest, form: AgendaItemForm | AgendaItemActionForm) -> None:
    for _field, errs in form.errors.items():
        for err in errs:
            messages.error(request, str(err))


def _apply(item: AgendaItem, data: dict[str, Any], request: HttpRequest) -> None:
    for name in _TEXT_FIELDS:
        setattr(item, name, str(data.get(name) or "").strip())
    item.date = data["date"]
    item.is_published = bool(data.get("is_published"))
    upload = request.FILES.get("image")
    if upload is not None:
        item.image = upload


class WebsiteAgendaSettingsView(SettingsTabView):
    tab_slug = "agenda"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        today = timezone.localdate()
        items = list(AgendaItem.objects.filter(tenant=tenant))
        return {
            "agenda_upcoming": [i for i in items if i.date >= today],
            "agenda_past": [i for i in items if i.date < today][::-1],
            "agenda_feed_path": "/api/website/agenda/",
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        action = request.POST.get("action", "")
        if action in ("create", "update"):
            self._save(request, create=action == "create")
        elif action == "delete":
            self._delete(request)
        elif action == "toggle":
            self._toggle(request)
        return "handled"

    def _save(self, request: HttpRequest, *, create: bool) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = AgendaItemForm(request.POST, request.FILES, tenant=tenant)
        if not form.is_valid():
            _report_errors(request, form)
            return
        d = form.cleaned_data
        if create:
            item = AgendaItem(tenant=tenant)
        else:
            found = AgendaItem.objects.filter(tenant=tenant, pk=d.get("item_id") or 0).first()
            if found is None:
                messages.error(request, _("Agenda-item niet gevonden."))
                return
            item = found
        _apply(item, d, request)
        try:
            item.save()
        except ValidationError as e:
            messages.error(request, "; ".join(e.messages))
            return
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="website_agenda_created" if create else "website_agenda_updated",
            target_type="website_agenda_item",
            target_id=item.pk,
            target_label=item.title,
            request=request,
        )
        if create:
            messages.success(
                request, _('Agenda-item "%(titel)s" aangemaakt.') % {"titel": item.title}
            )
        else:
            messages.success(
                request, _('Agenda-item "%(titel)s" bijgewerkt.') % {"titel": item.title}
            )

    def _find(self, request: HttpRequest) -> AgendaItem | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = AgendaItemActionForm(request.POST, tenant=tenant)
        if not form.is_valid():
            messages.error(request, _("Agenda-item niet gevonden."))
            return None
        item = AgendaItem.objects.filter(tenant=tenant, pk=form.cleaned_data["item_id"]).first()
        if item is None:
            messages.error(request, _("Agenda-item niet gevonden."))
        return item

    def _delete(self, request: HttpRequest) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        item = self._find(request)
        if item is None:
            return
        title = item.title
        item.delete()
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="website_agenda_deleted",
            target_type="website_agenda_item",
            target_label=title,
            request=request,
        )
        messages.success(request, _('Agenda-item "%(titel)s" verwijderd.') % {"titel": title})

    def _toggle(self, request: HttpRequest) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        item = self._find(request)
        if item is None:
            return
        item.is_published = not item.is_published
        AgendaItem.objects.filter(tenant=tenant, pk=item.pk).update(is_published=item.is_published)
        if item.is_published:
            messages.success(
                request, _('Agenda-item "%(titel)s" is nu gepubliceerd.') % {"titel": item.title}
            )
        else:
            messages.success(
                request, _('Agenda-item "%(titel)s" is nu verborgen.') % {"titel": item.title}
            )
