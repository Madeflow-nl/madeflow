"""Settings-tab "Actiecodes": alleen HTTP; regels en logging in promotions.services.admin."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.services.host_urls import host_url
from core.views_settings_base import SettingsTabView
from pricing.services import bitcoin_configured
from promotions.forms import PromoCodeActionForm, PromoCodeForm, reward_choices
from promotions.models import PromoCode
from promotions.services.admin import (
    delete_promo_code,
    promo_overview,
    sats_warning,
    save_promo_code,
    toggle_promo_code,
)

NOT_FOUND = gettext_lazy("Actiecode niet gevonden.")


def _report_errors(request: HttpRequest, form: PromoCodeForm | PromoCodeActionForm) -> None:
    for _field, errs in form.errors.items():
        for err in errs:
            messages.error(request, str(err))


class PromoCodesSettingsView(SettingsTabView):
    tab_slug = "actiecodes"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        return {
            "promo_rows": promo_overview(tenant),
            "promo_products": reward_choices(tenant),
            "promo_kinds": PromoCode.KIND_CHOICES,
            "promo_bitcoin_ready": bitcoin_configured(tenant),
            # Deeplink (docs/features/actiecodes.md): https://<winkeldomein>/?code=<CODE>
            "promo_link_base": f"{host_url(tenant.get_shop_domain())}/?code=",
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        action = request.POST.get("action", "")
        if action in ("create", "update"):
            self._save(request, create=action == "create")
        elif action in ("toggle", "delete"):
            self._act(request, action)
        return "handled"

    def _find(self, request: HttpRequest, item_id: int | None) -> PromoCode | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        promo: PromoCode | None = (
            PromoCode.objects.for_tenant(tenant).filter(pk=item_id or 0).first()
        )
        if promo is None:
            messages.error(request, NOT_FOUND)
        return promo

    def _save(self, request: HttpRequest, *, create: bool) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = PromoCodeForm(request.POST, tenant=tenant)
        if not form.is_valid():
            _report_errors(request, form)
            return
        data = form.cleaned_data
        promo = None if create else self._find(request, data.get("item_id"))
        if not create and promo is None:
            return
        try:
            saved = save_promo_code(
                tenant=tenant, actor=request.user, data=data, promo=promo, request=request
            )
        except (ValueError, ValidationError) as exc:
            messages.error(request, "; ".join(getattr(exc, "messages", [str(exc)])))
            return
        if create:
            messages.success(request, _("Actiecode %(code)s aangemaakt.") % {"code": saved.code})
        else:
            messages.success(request, _("Actiecode %(code)s bijgewerkt.") % {"code": saved.code})
        warning = sats_warning(tenant, saved)
        if warning:
            messages.warning(request, warning)

    def _act(self, request: HttpRequest, action: str) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = PromoCodeActionForm(request.POST, tenant=tenant)
        if not form.is_valid():
            messages.error(request, NOT_FOUND)
            return
        promo = self._find(request, form.cleaned_data["item_id"])
        if promo is None:
            return
        if action == "toggle":
            toggle_promo_code(tenant=tenant, actor=request.user, promo=promo, request=request)
            if promo.is_active:
                text = _("Actiecode %(code)s staat nu aan.")
            else:
                text = _("Actiecode %(code)s staat nu uit.")
            messages.success(request, text % {"code": promo.code})
            return
        try:
            delete_promo_code(tenant=tenant, actor=request.user, promo=promo, request=request)
        except ValueError as exc:
            messages.error(request, str(exc))
            return
        messages.success(request, _("Actiecode %(code)s verwijderd.") % {"code": promo.code})
