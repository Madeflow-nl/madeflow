"""Serializers voor product-app endpoints.

Volgt CLAUDE.md security conventies (ADR-0002 regel 1): alle JSON input via
Serializer, geen request.data.get()/request.body-parsing in views.
Serializer.validated_data is de single source of truth voor wat de view ziet.
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from products.models import ProductCategory

ALL_TOKEN = "all"


class ProductReorderSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor het reorder-endpoint: lijst van product-ids in gewenste volgorde."""

    ids = serializers.ListField(
        child=serializers.IntegerField(),
        allow_empty=False,
        error_messages={
            "required": "ids is verplicht (lijst van product-IDs).",
            "empty": "ids is verplicht (lijst van product-IDs).",
            "not_a_list": "ids is verplicht (lijst van product-IDs).",
        },
    )


class CategoryAllesReorderSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor de categorie-reorder met optionele 'Alles'-tab-positie.

    ``order`` is een lijst van categorie-IDs (gehele getallen) met hooguit één
    literal ``"all"`` die de positie van de Alles-tab markeert. De buitendeur
    valideert de structuur (ints + ≤1 all-token) én de eigen-tenant-ownership
    (tenant via ``context["tenant"]``); de service her-valideert fail-closed
    (ADR-0002 regel 2).
    """

    order = serializers.ListField(
        allow_empty=False,
        error_messages={
            "required": "order is verplicht (lijst van categorie-IDs en optioneel 'all').",
            "empty": "order is verplicht (lijst van categorie-IDs en optioneel 'all').",
            "not_a_list": "order is verplicht (lijst van categorie-IDs en optioneel 'all').",
        },
    )

    def validate_order(self, value: list[Any]) -> list[int | str]:
        """Elk item is een categorie-id (int) of het literal ``"all"``; hooguit één all-token."""
        normalized: list[int | str] = []
        all_count = 0
        for item in value:
            if item == ALL_TOKEN:
                all_count += 1
                normalized.append(ALL_TOKEN)
            elif isinstance(item, int) and not isinstance(item, bool):
                normalized.append(item)
            else:
                raise serializers.ValidationError(
                    "order mag alleen categorie-IDs (gehele getallen) en hooguit één 'all' bevatten."
                )
        if all_count > 1:
            raise serializers.ValidationError("order mag hooguit één 'all'-token bevatten.")
        return normalized

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Cross-field: alle int-IDs horen bij de tenant (ownership aan de buitendeur)."""
        tenant = self.context.get("tenant")
        if tenant is None:
            return attrs
        cat_ids = [item for item in attrs["order"] if item != ALL_TOKEN]
        owned = set(
            ProductCategory.objects.for_tenant(tenant)
            .filter(pk__in=cat_ids)
            .values_list("pk", flat=True)
        )
        if set(cat_ids) != owned:
            raise serializers.ValidationError(
                "Eén of meer categorie-IDs behoren niet tot deze bakkerij."
            )
        return attrs


class CategoryUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor de categorie-PATCH (ADR-0002 regel 1): partial update.

    Alleen meegestuurde velden komen in ``validated_data`` (geen defaults), zodat
    de view per veld bepaalt of het gezet wordt - hetzelfde 'alleen wat je stuurt'-
    gedrag als de vorige rauwe ``body.get``, nu gevalideerd en getypeerd.
    """

    name = serializers.CharField(required=False, max_length=100)
    is_active = serializers.BooleanField(required=False)
    show_in_pos = serializers.BooleanField(required=False)
    show_in_webshop = serializers.BooleanField(required=False)
    hide_products_from_webshop = serializers.BooleanField(required=False)
    hide_products_from_ophaalpunt = serializers.BooleanField(required=False)
    ledger_category = serializers.CharField(required=False, allow_blank=True, max_length=50)
    zoektekst = serializers.CharField(required=False, allow_blank=True, max_length=200)

    def validate_name(self, value: str) -> str:
        """Naam mag, indien meegestuurd, niet leeg zijn (matcht de oude check)."""
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Naam is verplicht.")
        return cleaned
