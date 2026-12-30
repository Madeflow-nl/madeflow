"""Settings tab view for products: prijscategorieen."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.db.models import Count
from django.http import HttpRequest
from django.utils.translation import gettext, ngettext

from accounts.models import CustomerAccount
from accounts.services.override_query import overrides_q
from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView

from .forms import PriceCategoryActionForm, PriceCategoryForm
from .models import PriceCategory


class PrijscategorieenSettingsView(SettingsTabView):
    tab_slug = "prijscategorieen"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        price_categories = list(
            PriceCategory.objects.for_tenant(tenant).select_related("source_category")
        )
        override_counts = self._override_counts_by_category(tenant)
        fulfilment_labels = {
            value: gettext(label) for value, label in tenant.FULFILMENT_MODE_CHOICES
        }
        for category in price_categories:
            category.override_count = override_counts.get(category.pk, 0)
            category.fulfilment_label = fulfilment_labels.get(category.fulfilment_mode, "")
        return {
            "tenant_fulfilment_label": fulfilment_labels.get(tenant.fulfilment_mode, ""),
            "price_categories": price_categories,
            "price_category_form": PriceCategoryForm(tenant=tenant),
            "base_price_categories": (
                PriceCategory.objects.for_tenant(tenant)
                .filter(source_category__isnull=True, is_active=True)
                .order_by("display_order")
            ),
        }

    @staticmethod
    def _override_counts_by_category(tenant: Any) -> dict[int, int]:
        """Aantal afwijkende klanten per prijscategorie, in EEN geaggregeerde query.

        Telt alleen actieve, niet-gearchiveerde klanten mee (beslissing 2 uit het
        plan). Tenant-scoped via `for_tenant`.
        """
        rows = (
            CustomerAccount.objects.for_tenant(tenant)
            .filter(overrides_q())
            .filter(is_active=True, customer__is_archived=False)
            .values("customer__price_category")
            .annotate(n=Count("pk"))
        )
        return {row["customer__price_category"]: row["n"] for row in rows}

    def handle_post(self, request: HttpRequest) -> str | None:
        from django.db.models import ProtectedError

        tenant = request.tenant  # type: ignore[attr-defined]
        action = request.POST.get("action", "")

        if action == "create":
            form = PriceCategoryForm(request.POST, tenant=tenant)
            if form.is_valid():
                category = form.save(commit=False)
                category.tenant = tenant
                category.save()
                # Materialize derived prices for new derived categories
                if category.source_category_id is not None:
                    from pricing.materialization import materialize_derived_prices

                    materialize_derived_prices(category)
                log_activity(
                    tenant=tenant,
                    actor=request.user,
                    action="settings_updated",
                    target_type="tenant",
                    target_id=tenant.pk,
                    target_label="Tab: prijscategorieen",
                    request=request,
                )
                messages.success(
                    request,
                    gettext('Prijscategorie "%(naam)s" aangemaakt.') % {"naam": category.name},
                )
            else:
                for field, errors in form.errors.items():
                    for error in errors:
                        messages.error(
                            request,
                            f"{form.fields[field].label if field in form.fields else field}: {error}",
                        )
            return "handled"

        elif action == "update":
            action_form = PriceCategoryActionForm(request.POST, tenant=tenant)
            if not action_form.is_valid():
                return "handled"
            try:
                category = PriceCategory.objects.for_tenant(tenant).get(
                    pk=action_form.cleaned_data["category_id"]
                )
            except PriceCategory.DoesNotExist:
                messages.error(request, gettext("Prijscategorie niet gevonden."))
                return "handled"
            form = PriceCategoryForm(request.POST, instance=category, tenant=tenant, is_edit=True)
            if form.is_valid():
                form.save()
                # Re-materialize if derived category settings changed
                if category.source_category_id is not None:
                    from pricing.materialization import materialize_derived_prices

                    materialize_derived_prices(category)
                log_activity(
                    tenant=tenant,
                    actor=request.user,
                    action="settings_updated",
                    target_type="tenant",
                    target_id=tenant.pk,
                    target_label="Tab: prijscategorieen",
                    request=request,
                )
                messages.success(
                    request,
                    gettext('Prijscategorie "%(naam)s" bijgewerkt.') % {"naam": category.name},
                )
            else:
                for field, errors in form.errors.items():
                    for error in errors:
                        messages.error(
                            request,
                            f"{form.fields[field].label if field in form.fields else field}: {error}",
                        )
            return "handled"

        elif action == "reset_derived":
            action_form = PriceCategoryActionForm(request.POST, tenant=tenant)
            if not action_form.is_valid():
                return "handled"
            try:
                category = PriceCategory.objects.for_tenant(tenant).get(
                    pk=action_form.cleaned_data["category_id"]
                )
            except PriceCategory.DoesNotExist:
                messages.error(request, gettext("Prijscategorie niet gevonden."))
                return "handled"
            if not category.source_category:
                messages.error(
                    request, gettext("Alleen afgeleide categorieën kunnen gereset worden.")
                )
                return "handled"
            from pricing.materialization import reset_derived_prices

            result = reset_derived_prices(
                category, include_variants=action_form.cleaned_data["include_variants"]
            )
            count = result["created"] + result["updated"]
            log_activity(
                tenant=tenant,
                actor=request.user,
                action="settings_updated",
                target_type="tenant",
                target_id=tenant.pk,
                target_label=f"Tab: prijscategorieen - reset {category.name}",
                request=request,
            )
            messages.success(
                request,
                ngettext(
                    '%(aantal)s prijs herberekend voor "%(naam)s".',
                    '%(aantal)s prijzen herberekend voor "%(naam)s".',
                    count,
                )
                % {"aantal": count, "naam": category.name},
            )
            return "handled"

        elif action == "delete":
            action_form = PriceCategoryActionForm(request.POST, tenant=tenant)
            if not action_form.is_valid():
                return "handled"
            try:
                category = PriceCategory.objects.for_tenant(tenant).get(
                    pk=action_form.cleaned_data["category_id"]
                )
            except PriceCategory.DoesNotExist:
                messages.error(request, gettext("Prijscategorie niet gevonden."))
                return "handled"

            if category.is_default:
                messages.error(
                    request, gettext("De standaardcategorie kan niet verwijderd worden.")
                )
                return "handled"

            try:
                name = category.name
                category.delete()
                log_activity(
                    tenant=tenant,
                    actor=request.user,
                    action="settings_updated",
                    target_type="tenant",
                    target_id=tenant.pk,
                    target_label="Tab: prijscategorieen",
                    request=request,
                )
                messages.success(
                    request, gettext('Prijscategorie "%(naam)s" verwijderd.') % {"naam": name}
                )
            except ProtectedError:
                messages.error(
                    request,
                    gettext(
                        'Prijscategorie "%(naam)s" is in gebruik en kan niet verwijderd worden.'
                    )
                    % {"naam": category.name},
                )
            return "handled"

        return None
