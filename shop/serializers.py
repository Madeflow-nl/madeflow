"""Serializers voor shop-app endpoints.

Volgt CLAUDE.md security conventies: alle JSON input via Serializer, geen
data.get() in views. Serializer.validated_data is de single source of truth
voor wat de view ziet.
"""

from __future__ import annotations

from django.utils.translation import gettext, gettext_lazy
from rest_framework import serializers

from shop.models import FaqItem


class FaqItemSerializer(serializers.ModelSerializer[FaqItem]):  # type: ignore[misc]
    """CRUD serializer voor FaqItem. sort_order is read-only (gezet door view)."""

    question = serializers.CharField(
        max_length=300,
        error_messages={
            "required": gettext_lazy("Vraag is verplicht."),
            "blank": gettext_lazy("Vraag is verplicht."),
            "max_length": gettext_lazy("Vraag mag maximaal 300 tekens zijn."),
        },
    )
    answer = serializers.CharField(allow_blank=True, required=False, default="")
    is_active = serializers.BooleanField(required=False, default=True)
    show_on_order_page = serializers.BooleanField(required=False, default=False)

    class Meta:
        model = FaqItem
        fields = ["id", "question", "answer", "sort_order", "is_active", "show_on_order_page"]
        read_only_fields = ["id", "sort_order"]

    def validate_question(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError(gettext("Vraag is verplicht."))
        return stripped


class FaqReorderSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor reorder-endpoint: lijst van item-ids in gewenste volgorde."""

    ids = serializers.ListField(
        child=serializers.IntegerField(),
        allow_empty=False,
        error_messages={
            "required": gettext_lazy("ids is verplicht (lijst)."),
            "empty": gettext_lazy("ids is verplicht (lijst)."),
            "not_a_list": gettext_lazy("ids is verplicht (lijst)."),
        },
    )


class FaqToggleSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor de show_faq toggle op tenant-niveau."""

    show_faq = serializers.BooleanField()
