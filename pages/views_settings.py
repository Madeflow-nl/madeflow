"""Settings tab view for pages: paginas."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import HttpRequest
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView
from pages.section_labels import section_type_choices
from pages.services_bijwerken import PaginaFout, werk_pagina_bij
from pages.views_settings_items import VOORVOEGSEL as ITEM_VOORVOEGSEL
from pages.views_settings_items import handle_item_actie
from pages.views_settings_secties import VOORVOEGSEL as SECTIE_VOORVOEGSEL
from pages.views_settings_secties import handle_sectie_actie

from .forms import PaginaActionForm, PaginaCreateForm, PaginaReorderForm, PaginaUpdateForm


class PaginasSettingsView(SettingsTabView):
    tab_slug = "paginas"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        from pages.models import Page

        tenant = request.tenant  # type: ignore[attr-defined]
        paginas = list(
            Page.objects.filter(tenant=tenant)
            .order_by("nav_order", "title")
            .prefetch_related("sections")
        )
        return {
            "tenant_pages": paginas,
            "sectie_types": section_type_choices(tenant),
            # Blokken bewerken heeft alleen zin met het thema aan; zonder thema
            # rendert de pagina nog de oude vrije tekst.
            "thema_aan": tenant.website_theme_enabled,
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        """Verdeel de actie over de pagina's zelf en de blokken erop.

        De blok-acties wonen in een eigen module: dit bestand zit al tegen de
        grens van wat één bestand mag zijn (ADR-0007), en de afhandeling van de
        pagina's is op zichzelf al lang genoeg.
        """
        tenant = request.tenant  # type: ignore[attr-defined]
        action = request.POST.get("action", "")

        if action.startswith(ITEM_VOORVOEGSEL):
            return handle_item_actie(request, tenant, action)
        if action.startswith(SECTIE_VOORVOEGSEL):
            return handle_sectie_actie(request, tenant, action)
        return self._handle_pagina_actie(request, tenant, action)

    def _handle_pagina_actie(self, request: HttpRequest, tenant: Any, action: str) -> str | None:
        from django.db.models import Max

        from pages.models import Page

        if action == "create":
            form = PaginaCreateForm(request.POST, tenant=tenant)
            if not form.is_valid():
                for _field, errs in form.errors.items():
                    for err in errs:
                        messages.error(request, str(err))
                return "handled"

            d = form.cleaned_data
            if Page.objects.filter(tenant=tenant, slug=d["slug"]).exists():
                messages.error(
                    request,
                    _('Er bestaat al een pagina met slug "%(slug)s".') % {"slug": d["slug"]},
                )
                return "handled"

            max_order = (
                Page.objects.filter(tenant=tenant).aggregate(Max("nav_order")).get("nav_order__max")
                or 0
            )

            page = Page.objects.create(
                tenant=tenant,
                title=d["title"],
                slug=d["slug"],
                page_type=d["page_type"],
                content=d["content"],
                meta_description=d["meta_description"],
                show_in_nav=d["show_in_nav"],
                external_url=d["external_url"],
                nav_order=max_order + 1,
            )
            log_activity(
                tenant=tenant,
                actor=request.user,
                action="page_created",
                target_type="page",
                target_id=page.pk,
                target_label=page.title,
                request=request,
            )
            messages.success(request, _('Pagina "%(titel)s" aangemaakt.') % {"titel": d["title"]})
            return "handled"

        elif action == "update":
            update_form = PaginaUpdateForm(request.POST, tenant=tenant)
            if not update_form.is_valid():
                for _field, errs in update_form.errors.items():
                    for err in errs:
                        messages.error(request, str(err))
                return "handled"

            d = update_form.cleaned_data
            try:
                page = werk_pagina_bij(tenant, d["page_id"], d, actor=request.user, request=request)
            except PaginaFout as exc:
                messages.error(request, str(exc))
                return "handled"
            messages.success(request, _('Pagina "%(titel)s" bijgewerkt.') % {"titel": page.title})
            return "handled"

        elif action == "delete":
            action_form = PaginaActionForm(request.POST, tenant=tenant)
            if not action_form.is_valid():
                messages.error(request, _("Pagina niet gevonden."))
                return "handled"
            try:
                page = Page.objects.get(pk=action_form.cleaned_data["page_id"], tenant=tenant)
            except Page.DoesNotExist:
                messages.error(request, _("Pagina niet gevonden."))
                return "handled"

            if page.is_system:
                messages.error(request, _("Systeempagina's kunnen niet verwijderd worden."))
                return "handled"

            name = page.title
            page.delete()
            log_activity(
                tenant=tenant,
                actor=request.user,
                action="page_deleted",
                target_type="page",
                target_label=name,
                request=request,
            )
            messages.success(request, _('Pagina "%(titel)s" verwijderd.') % {"titel": name})
            return "handled"

        elif action == "set_landing":
            action_form = PaginaActionForm(request.POST, tenant=tenant)
            if not action_form.is_valid():
                messages.error(request, _("Pagina niet gevonden."))
                return "handled"
            try:
                page = Page.objects.get(pk=action_form.cleaned_data["page_id"], tenant=tenant)
                page.is_landing = True
                page.save()
                messages.success(
                    request, _('"%(titel)s" is nu de landingspagina.') % {"titel": page.title}
                )
            except Page.DoesNotExist:
                messages.error(request, _("Pagina niet gevonden."))
            return "handled"

        elif action == "reorder":
            reorder_form = PaginaReorderForm(request.POST, tenant=tenant)
            if not reorder_form.is_valid():
                messages.error(request, _("Pagina niet gevonden."))
                return "handled"
            try:
                page = Page.objects.get(pk=reorder_form.cleaned_data["page_id"], tenant=tenant)
            except Page.DoesNotExist:
                messages.error(request, _("Pagina niet gevonden."))
                return "handled"

            pages = list(Page.objects.filter(tenant=tenant).order_by("nav_order", "title"))
            idx = next((i for i, p in enumerate(pages) if p.pk == page.pk), None)
            if idx is None:
                return "handled"

            direction = reorder_form.cleaned_data["direction"]
            if direction == "up" and idx > 0:
                pages[idx], pages[idx - 1] = pages[idx - 1], pages[idx]
            elif direction == "down" and idx < len(pages) - 1:
                pages[idx], pages[idx + 1] = pages[idx + 1], pages[idx]

            for i, p in enumerate(pages):
                if p.nav_order != i:
                    Page.objects.filter(pk=p.pk, tenant=tenant).update(nav_order=i)

            return "handled"

        return None
