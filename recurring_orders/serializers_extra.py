"""Serializers voor de eenmalige extra regel op een vaste bestelling.

Enige invoerlaag voor de API (ADR-0002): de view bindt hier, nooit op
`request.data`. Single-field validatie staat hier (bestaat het product in deze
tenant, aantal in bereik); de businessregels staan daarnaast fail-closed in
`services/extra_lines.py`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rest_framework import serializers

from recurring_orders.models import (
    EXTRA_LINE_MAX_QUANTITY,
    EXTRA_LINE_MIN_QUANTITY,
    ScheduleExtraLine,
)

if TYPE_CHECKING:
    from products.models import Product


class ExtraLineCreateSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    """Invoer voor het klaarzetten van een eenmalige extra."""

    product_id = serializers.IntegerField(
        error_messages={"required": "Kies een product.", "invalid": "Kies een geldig product."}
    )
    quantity = serializers.IntegerField(
        min_value=EXTRA_LINE_MIN_QUANTITY,
        max_value=EXTRA_LINE_MAX_QUANTITY,
        error_messages={
            "required": "Vul een aantal in.",
            "min_value": f"Kies minimaal {EXTRA_LINE_MIN_QUANTITY}.",
            "max_value": f"Kies maximaal {EXTRA_LINE_MAX_QUANTITY}.",
        },
    )

    def validate_product_id(self, value: int) -> int:
        """Het product moet in het assortiment van deze tenant staan en actief zijn."""
        from products.models import Product

        tenant = self.context.get("tenant")
        if tenant is None:
            raise serializers.ValidationError("Geen bakkerij in deze aanvraag.")
        if not Product.objects.for_tenant(tenant).filter(pk=value, is_active=True).exists():
            raise serializers.ValidationError("Dit product bestaat niet of is niet leverbaar.")
        return value

    def product(self) -> Product:
        """Het gevalideerde product; alleen na `is_valid()`."""
        from products.models import Product

        product: Product = Product.objects.for_tenant(self.context["tenant"]).get(
            pk=self.validated_data["product_id"]
        )
        return product


class ExtraLineReadSerializer(serializers.ModelSerializer[ScheduleExtraLine]):  # type: ignore[misc]
    """Uitvoer voor de kaart: wat er eenmalig klaarstaat en wat het kost."""

    product_name = serializers.SerializerMethodField()
    product_image_url = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()
    datum = serializers.SerializerMethodField()
    in_bestelling = serializers.SerializerMethodField()

    class Meta:
        model = ScheduleExtraLine
        fields = [
            "id",
            "product_id",
            "product_name",
            "product_image_url",
            "quantity",
            "amount",
            "datum",
            "in_bestelling",
        ]

    def get_product_name(self, obj: ScheduleExtraLine) -> str:
        return str(obj.product.name)

    def get_product_image_url(self, obj: ScheduleExtraLine) -> str:
        image = obj.product.image
        return str(image.url) if image else ""

    def get_amount(self, obj: ScheduleExtraLine) -> str | None:
        """Bedrag van deze regel voor deze klant, of None zonder live prijs."""
        from recurring_orders.services.mandate_overview import amount_for_line

        amount = amount_for_line(
            obj, obj.schedule.customer, context=self.context.get("prijscontext")
        )
        return None if amount is None else f"{amount:.2f}"

    def get_datum(self, obj: ScheduleExtraLine) -> str:
        """De dag waarop deze extra meegaat: die van zijn bestelling, of de eerstvolgende run."""
        from recurring_orders.services.extra_lines import extra_gaat_mee_met

        if obj.consumed_order_id is not None and obj.consumed_order is not None:
            dag = obj.consumed_order.fulfilment_date
            if dag is not None:
                return str(dag.isoformat())
        # Open extra: de kaart-serializer rekent deze datum één keer per kaart uit.
        bekend = self.context.get("gaat_mee_met")
        return str((bekend or extra_gaat_mee_met(obj.schedule)).isoformat())

    def get_in_bestelling(self, obj: ScheduleExtraLine) -> bool:
        """Of de extra al in een klaarstaande bestelling zit (en dus niet meer wacht op een run)."""
        return obj.consumed_order_id is not None
