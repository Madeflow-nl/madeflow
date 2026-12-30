"""Strikt outputcontract voor het oven-screenweekmanifest, versie 1 en 2.

Versie 2 is versie 1 met per productregel het product-id (ADR-0017).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from rest_framework import serializers

MAX_INT32 = 2_147_483_647
MAX_PRODUCT_LINES = 128
MAX_PRODUCT_NAME_BYTES = 80
MAX_WARNINGS = 7

DAY_STATUSES = ("open", "closed")
WARNING_CODES = ("work_on_closed_day", "work_outside_planning")

_UTC_SECONDS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_TENANT_SLUG = re.compile(r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")


class StrictSerializer(serializers.Serializer):  # type: ignore[misc]
    """Weiger onbekende en ontbrekende velden ook bij outputrepresentatie."""

    def _validate_shape(self, value: object) -> None:
        if not isinstance(value, Mapping):
            return
        supplied = set(value)
        expected = set(self.fields)
        errors: dict[str, list[str]] = {}
        for field_name in sorted(supplied - expected):
            errors[field_name] = ["Onbekend veld."]
        for field_name in sorted(expected - supplied):
            errors[field_name] = ["Dit veld is verplicht."]
        if errors:
            raise serializers.ValidationError(errors)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        self._validate_shape(data)
        return super().to_internal_value(data)  # type: ignore[no-any-return]

    def to_representation(self, instance: Any) -> dict[str, Any]:
        self._validate_shape(instance)
        return super().to_representation(instance)  # type: ignore[no-any-return]


class LowercaseUUID4Field(serializers.UUIDField):  # type: ignore[misc]
    """UUID die alleen de canonieke lowercase V4-tekstvorm accepteert."""

    def to_internal_value(self, data: Any) -> UUID:
        if not isinstance(data, str):
            self.fail("invalid", value=data)
        parsed: UUID = super().to_internal_value(data)
        if parsed.version != 4 or str(parsed) != data:
            self.fail("invalid", value=data)
        return parsed


class RFC3339UTCSecondsField(serializers.DateTimeField):  # type: ignore[misc]
    """UTC-tijd met exact hele seconden en afsluitende ``Z``."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("format", "%Y-%m-%dT%H:%M:%SZ")
        kwargs.setdefault("default_timezone", UTC)
        super().__init__(**kwargs)

    def to_internal_value(self, value: Any) -> datetime:
        if not isinstance(value, str) or _UTC_SECONDS.fullmatch(value) is None:
            self.fail("invalid", format="YYYY-MM-DDTHH:MM:SSZ")
        parsed: datetime = super().to_internal_value(value)
        if parsed.microsecond != 0 or parsed.utcoffset() != timedelta(0):
            self.fail("invalid", format="YYYY-MM-DDTHH:MM:SSZ")
        return parsed


def _bounded_count_field() -> serializers.IntegerField:
    return serializers.IntegerField(min_value=0, max_value=MAX_INT32)


def _validate_total(attrs: dict[str, Any]) -> dict[str, Any]:
    if attrs["total"] != attrs["ordered"] + attrs["stock"]:
        raise serializers.ValidationError({"total": "Moet gelijk zijn aan ordered plus stock."})
    return attrs


class OvenScreenProductSerializer(StrictSerializer):
    """Een niet-lege, begrensde productregel zonder identifiers of vrije tekst."""

    name = serializers.CharField(allow_blank=False, trim_whitespace=True)
    total = _bounded_count_field()
    ordered = _bounded_count_field()
    stock = _bounded_count_field()

    def validate_name(self, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_PRODUCT_NAME_BYTES:
            raise serializers.ValidationError("Productnaam is langer dan 80 UTF-8-bytes.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = _validate_total(attrs)
        if attrs["total"] == 0:
            raise serializers.ValidationError(
                {"total": "Een productregel moet groter dan nul zijn."}
            )
        return attrs


class OvenScreenDaySerializer(StrictSerializer):
    """Een van exact vier chronologische dagkaarten."""

    production_date = serializers.DateField()
    fulfilment_date = serializers.DateField()
    status = serializers.ChoiceField(choices=DAY_STATUSES)
    total = _bounded_count_field()
    ordered = _bounded_count_field()
    stock = _bounded_count_field()
    order_count = _bounded_count_field()
    products = OvenScreenProductSerializer(
        many=True,
        allow_empty=True,
        max_length=MAX_PRODUCT_LINES,
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = _validate_total(attrs)
        products = attrs["products"]
        for field_name in ("total", "ordered", "stock"):
            if sum(product[field_name] for product in products) != attrs[field_name]:
                raise serializers.ValidationError(
                    {field_name: f"Som van products.{field_name} wijkt af."}
                )
        if attrs["fulfilment_date"] < attrs["production_date"]:
            raise serializers.ValidationError(
                {"fulfilment_date": "Mag niet voor production_date liggen."}
            )
        return attrs


class OvenScreenWarningSerializer(StrictSerializer):
    """Geaggregeerde waarschuwing met uitsluitend vaste code en tellingen."""

    code = serializers.ChoiceField(choices=WARNING_CODES)
    production_date = serializers.DateField()
    total = _bounded_count_field()
    ordered = _bounded_count_field()
    stock = _bounded_count_field()
    order_count = _bounded_count_field()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        return _validate_total(attrs)


class OvenScreenManifestSerializer(StrictSerializer):
    """Volledig, strikt en versiegebonden oven-screenmanifest."""

    schema_version = serializers.IntegerField(min_value=1, max_value=1)
    manifest_id = LowercaseUUID4Field()
    tenant_slug = serializers.RegexField(regex=_TENANT_SLUG, max_length=50)
    generated_at = RFC3339UTCSecondsField()
    timezone = serializers.ChoiceField(choices=("Europe/Amsterdam",))
    week_start = serializers.DateField()
    week_end = serializers.DateField()
    data_state = serializers.ChoiceField(choices=("current",))
    days = OvenScreenDaySerializer(many=True, min_length=4, max_length=4)
    warnings = OvenScreenWarningSerializer(
        many=True,
        allow_empty=True,
        max_length=MAX_WARNINGS,
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        week_start = attrs["week_start"]
        week_end = attrs["week_end"]
        if week_start.weekday() != 0 or week_end != week_start + timedelta(days=7):
            raise serializers.ValidationError(
                {"week_end": "Week moet lopen van maandag tot de volgende maandag."}
            )

        production_dates = [day["production_date"] for day in attrs["days"]]
        if production_dates != sorted(set(production_dates)):
            raise serializers.ValidationError(
                {"days": "Productiedatums zijn niet strikt oplopend."}
            )
        if any(not week_start <= value < week_end for value in production_dates):
            raise serializers.ValidationError({"days": "Productiedatum valt buiten de week."})

        warning_keys = [
            (warning["production_date"], warning["code"]) for warning in attrs["warnings"]
        ]
        if warning_keys != sorted(set(warning_keys)):
            raise serializers.ValidationError(
                {"warnings": "Waarschuwingen zijn niet uniek en chronologisch gesorteerd."}
            )
        return attrs


class OvenScreenProductV2Serializer(OvenScreenProductSerializer):
    """Een productregel met het product-id, zodat een bak te melden is (ADR-0017)."""

    product_id = serializers.IntegerField(min_value=1, max_value=MAX_INT32)


class OvenScreenDayV2Serializer(OvenScreenDaySerializer):
    products = OvenScreenProductV2Serializer(
        many=True,
        allow_empty=True,
        max_length=MAX_PRODUCT_LINES,
    )


class OvenScreenManifestV2Serializer(OvenScreenManifestSerializer):
    """Manifest versie 2: gelijk aan versie 1, met product-ids."""

    schema_version = serializers.IntegerField(min_value=2, max_value=2)
    days = OvenScreenDayV2Serializer(many=True, min_length=4, max_length=4)


class OvenScreenWeekQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Querystring van de weekroute: welke manifestversie het apparaat wil."""

    schema_version = serializers.ChoiceField(choices=(1, 2), required=False, default=1)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        waarde: dict[str, Any] = super().to_internal_value(data)
        waarde["schema_version"] = int(waarde["schema_version"])
        return waarde
