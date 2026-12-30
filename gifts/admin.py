"""Minimaal campagnebeheer in de bestaande platform-admin.

Alleen superusers (``PlatformAdminSite``) en altijd binnen ``request.tenant``.
Zonder tenant-host ziet of wijzigt het beheer niets (fail-closed), ook al laat
``TenantFilteredAdminMixin`` op zo'n host normaal alles zien. Rechten zijn
alleen-lezen en tonen nooit de cadeaucode.
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.db.models import Count, Q, QuerySet
from django.forms import ModelForm
from django.http import HttpRequest

from core.admin import TenantFilteredAdminMixin
from core.models import Tenant
from gifts.forms import GiftCampaignAdminForm
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.campaign_admin import save_campaign


def _admin_tenant(request: HttpRequest) -> Tenant | None:
    tenant = getattr(request, "tenant", None)
    return tenant if isinstance(tenant, Tenant) else None


@admin.register(GiftCampaign)
class GiftCampaignAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[GiftCampaign]):
    form = GiftCampaignAdminForm
    list_display = ("name", "product", "is_active", "issued", "issuance_limit", "ends_at")
    list_filter = ("is_active",)
    fields = (
        "name",
        "slug",
        "product",
        "issuance_limit",
        "starts_at",
        "ends_at",
        "is_active",
        "persoonlijke_alinea",
        "validity_days",
        "created_at",
    )
    readonly_fields = ("validity_days", "created_at")

    def get_queryset(self, request: HttpRequest) -> QuerySet[GiftCampaign]:
        tenant = _admin_tenant(request)
        if tenant is None:
            return GiftCampaign.objects.none()
        qs: QuerySet[GiftCampaign] = super().get_queryset(request)
        return (
            qs.filter(tenant=tenant).select_related("product")
            # Zelfde telling als de limiet: alleen bevestigde rechten (B9).
            .annotate(_issued=Count("giftgrant", filter=Q(giftgrant__confirmed_at__isnull=False)))
        )

    @admin.display(description="Uitgegeven")
    def issued(self, obj: GiftCampaign) -> int:
        return int(getattr(obj, "_issued", 0))

    def get_form(
        self,
        request: HttpRequest,
        obj: GiftCampaign | None = None,
        change: bool = False,
        **kwargs: Any,
    ) -> type[ModelForm[GiftCampaign]]:
        base = super().get_form(request, obj, change=change, **kwargs)
        tenant = _admin_tenant(request)

        class TenantBoundForm(base):  # type: ignore[valid-type,misc]
            def __init__(self, *args: Any, **form_kwargs: Any) -> None:
                form_kwargs["tenant"] = tenant
                super().__init__(*args, **form_kwargs)

        return TenantBoundForm

    def save_model(
        self, request: HttpRequest, obj: GiftCampaign, form: ModelForm[GiftCampaign], change: bool
    ) -> None:
        tenant = _admin_tenant(request)
        if tenant is None:
            raise PermissionError("Geen bakkerij in deze beheersessie.")
        save_campaign(tenant, obj, actor=request.user, request=request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return _admin_tenant(request) is not None and super().has_add_permission(request)

    def has_change_permission(self, request: HttpRequest, obj: GiftCampaign | None = None) -> bool:
        tenant = _admin_tenant(request)
        if tenant is None or (obj is not None and obj.tenant_id != tenant.pk):
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: GiftCampaign | None = None) -> bool:
        return False


@admin.register(GiftGrant)
class GiftGrantAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[GiftGrant]):
    """Alleen-lezen overzicht van uitgegeven rechten; code en digest blijven verborgen."""

    list_display = ("pk", "campaign", "source", "product", "issued_at", "expires_at", "order")
    list_filter = ("source", "campaign")
    fields = (
        "campaign",
        "email",
        "first_name",
        "source",
        "referred_by",
        "product",
        "issued_at",
        "expires_at",
        "order",
    )
    readonly_fields = fields

    def get_queryset(self, request: HttpRequest) -> QuerySet[GiftGrant]:
        tenant = _admin_tenant(request)
        if tenant is None:
            return GiftGrant.objects.none()
        qs: QuerySet[GiftGrant] = super().get_queryset(request)
        return qs.filter(tenant=tenant).select_related("campaign", "product", "order")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: GiftGrant | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: GiftGrant | None = None) -> bool:
        return False
