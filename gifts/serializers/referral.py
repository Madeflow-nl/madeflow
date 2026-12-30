from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from core.email_fields import StrictEmailSerializerField


class GiftReferralPreviewSerializer(serializers.Serializer):  # type: ignore[misc]
    token = serializers.CharField(max_length=2048, trim_whitespace=False)
    email = StrictEmailSerializerField(max_length=254)
    giver_name = serializers.CharField(max_length=80)
    first_name = serializers.CharField(max_length=80)

    def validate_email(self, value: str) -> str:
        return value.strip().lower()


class GiftReferralSerializer(GiftReferralPreviewSerializer):
    send_requested = serializers.BooleanField(default=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["send_requested"] is not True:
            raise serializers.ValidationError({"send_requested": _("Bevestig het doorgeven.")})
        return attrs
