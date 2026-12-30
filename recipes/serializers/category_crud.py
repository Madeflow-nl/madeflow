"""DRF Serializers for recipe category CRUD endpoints.

Split from the monolithic serializers.py per CLAUDE.md file-size rule.
"""

from __future__ import annotations

from django.utils.translation import gettext as _
from rest_framework import serializers


class CategoryCreateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/categories/create/ payload."""

    name = serializers.CharField(max_length=50)
    color = serializers.CharField(required=False, default="#9a8d7e")
    display_order = serializers.IntegerField(required=False, default=0)

    def validate_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError(_("Categorienaam is verplicht"))
        return stripped


class CategoryUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/categories/<id>/update/ payload."""

    name = serializers.CharField(max_length=50, required=False)
    color = serializers.CharField(required=False)
    display_order = serializers.IntegerField(required=False)

    def validate_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError(_("Categorienaam is verplicht"))
        return stripped
