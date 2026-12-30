"""Serializers voor de capaciteit van producten (periodelimieten, dagafwijkingen, deegpools).

Afgesplitst uit ``api/serializers/product_mgmt.py`` (ADR-0007, bestandsgrootte); daar worden ze
nog doorgegeven voor bestaande imports.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext as _
from rest_framework import serializers

from products.models import DailyCapacityOverride, PeriodCapacityLimit


class PeriodCapacityLimitSerializer(serializers.ModelSerializer[PeriodCapacityLimit]):  # type: ignore[misc]
    """Eenmalige limiet voor een datum-bereik (nested op het product)."""

    # Schrijfbaar id: aanwezig = bestaande rij bijwerken, afwezig = nieuwe rij.
    id = serializers.IntegerField(required=False)
    # Nul is een aantal: capacity 0 = "deze periode niks verkopen" (uitverkocht).
    capacity = serializers.IntegerField(min_value=0)

    class Meta:
        model = PeriodCapacityLimit
        fields = ["id", "start_date", "end_date", "capacity"]

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        start = attrs.get("start_date")
        end = attrs.get("end_date")
        if start is not None and end is not None and start > end:
            raise serializers.ValidationError(
                {"end_date": _("Einddatum moet op of na de begindatum liggen.")}
            )
        return attrs


class DailyCapacityOverrideSerializer(serializers.ModelSerializer[DailyCapacityOverride]):  # type: ignore[misc]
    """Read-only dag-override (matrix-cap); schrijven loopt via de production dag-API."""

    class Meta:
        model = DailyCapacityOverride
        fields = ["date", "capacity"]
        read_only_fields = ["date", "capacity"]


class PoolBakSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een bak in de pot-rij: datum, kilo's, en waar dat getal vandaan komt.

    ``schedule_kilos`` is alleen gevuld bij een uitzondering en bevat dan wat het
    weekschema zei, zodat de modal "uitzondering (weekschema 95)" kan tonen.
    """

    date = serializers.DateField(read_only=True)
    kilos = serializers.DecimalField(max_digits=8, decimal_places=3, read_only=True)
    is_override = serializers.BooleanField(read_only=True)
    schedule_kilos = serializers.DecimalField(
        max_digits=8, decimal_places=3, read_only=True, allow_null=True
    )


class PoolDetailSerializer(serializers.Serializer):  # type: ignore[misc]
    """Het pot-detail van de pool-laag: welke pot, welke bakken, wat erin zit.

    Besteld en extra zijn van de HELE pot in dit venster, niet van het product
    waarvan de modal open staat: de kilo's zijn van de bak, niet van een product.
    Kilo's met drie decimalen, dezelfde vorm als het pot-scherm ze stuurt.
    """

    pool_id = serializers.IntegerField(read_only=True)
    pool_name = serializers.CharField(read_only=True)
    bakken = PoolBakSerializer(many=True, read_only=True)
    ordered_kilos = serializers.DecimalField(max_digits=8, decimal_places=3, read_only=True)
    extra_kilos = serializers.DecimalField(max_digits=8, decimal_places=3, read_only=True)
    free_kilos = serializers.DecimalField(max_digits=8, decimal_places=3, read_only=True)
    # Deeg van één stuk van het geopende product; null zonder gewicht. De modal
    # rekent hiermee vrije kilo's om naar stuks.
    kilos_per_piece = serializers.DecimalField(
        max_digits=8, decimal_places=3, read_only=True, allow_null=True
    )


class CapacityLayerSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén cap-laag uit ``get_capacity_breakdown`` (read-only response-shape).

    Twee tellingen op week- en periode-lagen, en het verschil is belangrijk:

    * ``ordered`` BEGRENST. Dagen met een eigen dag-instelling zijn weggestreept,
      want die worden door hun eigen getal begrensd. ``available`` en
      ``effective_available`` rekenen hierop.
    * ``ordered_total`` INFORMEERT. Alles wat er werkelijk in het venster staat,
      inclusief die dagen. Hiermee bouwt de modal "hiermee kom je deze week op
      37"; gebruik het nooit om beschikbaarheid te bepalen.

    ``exceeds_by`` is hoeveel ``ordered_total`` boven ``capacity`` uitkomt (0 =
    past nog). Alle drie zijn null op de twee dag-rijen en op lagen zonder cap.
    De service rekent ze uit; deze serializer geeft alleen door.

    ``ordered`` is geclaimd: bestellingen plus de extra uit de productiematrix
    (``Tenant.extra_telt_in_limiet``). ``extra`` zegt welk deel daarvan extra is,
    zodat de modal "32 besteld + 10 winkel" kan tonen; null op pot en voorraad.
    """

    kind = serializers.CharField(read_only=True)
    window_start = serializers.DateField(read_only=True)
    window_end = serializers.DateField(read_only=True)
    capacity = serializers.IntegerField(read_only=True, allow_null=True)
    ordered = serializers.IntegerField(read_only=True)
    available = serializers.IntegerField(read_only=True, allow_null=True)
    binding = serializers.BooleanField(read_only=True)
    period_id = serializers.IntegerField(read_only=True, allow_null=True)
    ordered_total = serializers.IntegerField(read_only=True, allow_null=True)
    exceeds_by = serializers.IntegerField(read_only=True, allow_null=True)
    extra = serializers.IntegerField(read_only=True, allow_null=True)
    # Alleen gevuld op de pot-rij; op elke andere laag null.
    pool = PoolDetailSerializer(read_only=True, allow_null=True)


class CapacityBreakdownSerializer(serializers.Serializer):  # type: ignore[misc]
    """Response van het capacity-breakdown endpoint (limieten-modal)."""

    layers = CapacityLayerSerializer(many=True, read_only=True)
    effective_available = serializers.IntegerField(read_only=True, allow_null=True)
    root_id = serializers.IntegerField(read_only=True)
    # Alleen gevuld als er een ``prepared``-laag is (deeg ligt vast); het moment
    # waarop het deeg vastgelegd werd, voor de melding in de modal.
    prepared_since = serializers.DateTimeField(read_only=True, allow_null=True)


class CapacityBreakdownQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Query-validatie voor het breakdown-endpoint; datum verplicht (fail-closed)."""

    date = serializers.DateField(required=True)


class CapacityOverrideSerializer(serializers.Serializer):  # type: ignore[misc]
    """Schrijf-payload voor de dag-override (fulfilment-datum).

    ``capacity`` null wist de override; 0 is een aantal (uitverkocht);
    negatief of tekst faalt aan de buitendeur (fail-closed).
    """

    date = serializers.DateField(required=True)
    capacity = serializers.IntegerField(required=True, allow_null=True, min_value=0)
