"""Eén inputpad voor HTML-formulieren en JSON; tenant/config komt van de server."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext
from rest_framework import serializers

from core.email_fields import StrictEmailSerializerField


class GiftSignupSerializer(serializers.Serializer):  # type: ignore[misc]
    email = StrictEmailSerializerField(max_length=254)
    first_name = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    newsletter_requested = serializers.BooleanField(default=False)

    def validate_email(self, value: str) -> str:
        return value.strip().lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["newsletter_requested"] is not True:
            raise serializers.ValidationError(
                {"newsletter_requested": gettext("Bevestig je aanmelding.")}
            )
        return attrs


class GiftConfirmSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén POST uit de webshop na de klik in de aanmeldmail: alleen het confirm-token.

    De klik zelf is de bewuste keuze (de mail zegt dat erbij); de service toetst
    token, doel, tenant, verval en of het een eigen aanmelding is.
    """

    token = serializers.CharField(max_length=512, trim_whitespace=False)


class GiftResendSerializer(serializers.Serializer):  # type: ignore[misc]
    email = StrictEmailSerializerField(max_length=254)
    resend_requested = serializers.BooleanField(default=False)
    request_id = serializers.UUIDField()

    def validate_email(self, value: str) -> str:
        return value.strip().lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["resend_requested"] is not True:
            raise serializers.ValidationError(
                {"resend_requested": gettext("Bevestig je mailaanvraag.")}
            )
        return attrs
