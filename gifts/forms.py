"""Beheerformulier voor cadeaucampagnes (Django-admin, alleen platformbeheer)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.core.exceptions import ValidationError

from core.models import Tenant
from gifts.models import GiftCampaign
from gifts.services.campaign_admin import campaign_activation_problems
from products.models import Product


class GiftCampaignAdminForm(forms.ModelForm):  # type: ignore[type-arg]
    """Buitendeur: tenantgebonden productkeuze en nette melding bij onvolledig activeren.

    ``save_campaign`` controleert dezelfde activeringsregels opnieuw als vangnet.
    """

    class Meta:
        model = GiftCampaign
        fields = (
            "name",
            "slug",
            "product",
            "issuance_limit",
            "starts_at",
            "ends_at",
            "is_active",
            "persoonlijke_alinea",
        )

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None and self.instance.pk is None:
            self.instance.tenant = tenant
        product_field = self.fields.get("product")
        if isinstance(product_field, forms.ModelChoiceField):
            product_field.queryset = (
                Product.objects.filter(tenant=tenant, is_archived=False, is_boeking=False)
                if tenant is not None
                else Product.objects.none()
            )

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        if self.tenant is None or self.instance.tenant_id != self.tenant.pk:
            raise ValidationError("Open het campagnebeheer via het domein van deze bakkerij.")
        if cleaned.get("is_active") and not self.errors:
            candidate = GiftCampaign(
                pk=self.instance.pk,
                tenant=self.tenant,
                product=cleaned["product"],
                issuance_limit=cleaned["issuance_limit"],
                starts_at=cleaned["starts_at"],
                ends_at=cleaned["ends_at"],
                is_active=True,
            )
            problems = campaign_activation_problems(self.tenant, candidate)
            if problems:
                raise ValidationError(problems)
        return cleaned
