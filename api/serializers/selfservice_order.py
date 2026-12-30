"""Serializer voor de publieke self-service ophaalpunt-bestelling (ophaalpunt-QR).

De buitendeur (ADR-0002) voor de grab-and-go-flow: de klant kiest alleen regels
(product + aantal + optionele opties); prijs en BTW komen server-side uit de
catalogus, er is bewust GEEN bedrag-veld. Kanaal-regel: alleen producten die de
catalogus aan een anonieme klant toont zijn bestelbaar - kassa-only producten
worden hier geweigerd, ook al verkoopt de kassa die via dezelfde gedeelde
service (``start_counter_qr_payment``) expres wel. Die restrictie hoort dus aan
de buitendeur en NIET in de service.
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from core.constants import MAX_LINES_PER_ORDER, MAX_QUANTITY_PER_LINE
from core.email_fields import StrictEmailSerializerField
from products.models import Product


class SelfServiceLineSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén regel van de grab-and-go-bestelling (geen prijs, geen custom_text)."""

    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QUANTITY_PER_LINE)
    selected_option_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=list,
        max_length=MAX_LINES_PER_ORDER,
    )


class SelfServiceOrderSerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideer de door de klant gekozen regels. Zie module-docstring."""

    lines = SelfServiceLineSerializer(many=True, min_length=1, max_length=MAX_LINES_PER_ORDER)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    turnstile_token = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.UUIDField(required=False, allow_null=True, default=None)

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        """Cross-field: elke regel moet een voor de klant bestelbaar product zijn."""
        self._validate_lines_orderable(data)
        return data

    def _validate_lines_orderable(self, data: dict[str, Any]) -> None:
        """Buitendeur (ADR-0002 R2): alleen producten die de catalogus aan een
        anonieme klant toont zijn bestelbaar - tenant-scoped, actief en
        ``visible_for_ophaalpunt``, identiek aan de ophaalpunt-catalogus (product-vinkje
        alleen-kassa sluit uit, categorie-schakelaar Ophaalpunt telt en Webshop niet; een
        variant volgt zijn hoofdproduct). Eén query dekt in één keer
        cross-tenant, kassa-only, inactieve en onbestaande producten; ontbrekend
        -> 400 (getoonde == afgerekend). Het fail-closed vangnet (tenant-scope +
        geldige prijs) zit in ``create_order`` voor callers die dit overslaan.
        """
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return
        requested = {line["product_id"] for line in data["lines"]}
        orderable = set(
            Product.objects.for_tenant(tenant)
            .filter(is_active=True)
            .visible_for_ophaalpunt()
            .filter(pk__in=requested)
            .values_list("pk", flat=True)
        )
        if requested - orderable:
            raise serializers.ValidationError(
                {"lines": "Een of meer producten zijn niet (meer) beschikbaar op dit ophaalpunt."}
            )
