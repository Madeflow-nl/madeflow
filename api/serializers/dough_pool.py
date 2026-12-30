"""Serializers voor pot-beheer in de backoffice.

De buitendeur uit ADR-0002: alle invoer voor een deegpot, zijn leden en de
uitzondering op een losse bakdag komt hierlangs, nooit rechtstreeks uit
``request.data``. Het weekschema wordt gevalideerd met dezelfde functie die op
het model staat, zodat de nette 400 en het vangnet in de service niet uit elkaar
kunnen lopen.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext
from rest_framework import serializers

from products.models import Product
from products.models.dough_pool import validate_bake_schedule
from recipes.models import Recipe

__all__ = [
    "DoughPoolDayKilosSerializer",
    "DoughPoolMembersSerializer",
    "DoughPoolSerializer",
]


class DoughPoolSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een deegpot: naam, weekschema, actief-vlag en het bron-recept."""

    name = serializers.CharField(max_length=100)
    bake_schedule = serializers.JSONField()
    is_active = serializers.BooleanField(default=True)
    recipe_id = serializers.IntegerField(required=False, allow_null=True)

    def validate_recipe_id(self, value: int | None) -> int | None:
        """Alleen een recept van deze bakkerij; de service weigert het ook nog eens."""
        if value is None:
            return value
        tenant = self.context["tenant"]
        if not Recipe.objects.for_tenant(tenant).filter(pk=value).exists():
            raise serializers.ValidationError(gettext("Onbekend recept."))
        return value

    def validate_bake_schedule(self, value: Any) -> dict[str, Any]:
        """Dezelfde vormcontrole als op het model, als nette 400."""
        try:
            validate_bake_schedule(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return dict(value)


class DoughPoolMemberSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een lid: het product plus een eventueel handmatig deeggewicht."""

    product_id = serializers.IntegerField()
    manual_dough_grams = serializers.DecimalField(
        max_digits=8, decimal_places=2, required=False, allow_null=True, min_value=1
    )


class DoughPoolMembersSerializer(serializers.Serializer):  # type: ignore[misc]
    """De volledige ledenlijst van een pot; wat er niet in staat, valt eruit."""

    members = DoughPoolMemberSerializer(many=True)

    def validate_members(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Geen dubbele producten, en alleen producten van deze bakkerij.

        Dubbel telt op capacity-root-niveau: twee varianten van hetzelfde product
        landen op dezelfde root en zouden na de-duplicatie willekeurig een van
        beide handmatige gewichten houden.
        """
        ids = [lid["product_id"] for lid in value]
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError(
                gettext("Een product kan maar een keer in de lijst staan.")
            )

        tenant = self.context["tenant"]
        producten = list(
            Product.objects.for_tenant(tenant).filter(pk__in=ids).select_related("parent")
        )
        ontbrekend = [pk for pk in ids if pk not in {p.pk for p in producten}]
        if ontbrekend:
            raise serializers.ValidationError(
                gettext("Onbekend product: %(producten)s.")
                % {"producten": ", ".join(str(pk) for pk in ontbrekend)}
            )
        roots = [product.capacity_root.pk for product in producten]
        if len(set(roots)) != len(roots):
            raise serializers.ValidationError(
                gettext("Twee regels wijzen naar hetzelfde product; kies er een van.")
            )
        return value


class DoughPoolDayKilosSerializer(serializers.Serializer):  # type: ignore[misc]
    """De uitzondering op een losse bakdag: datum plus kilo's, of leeg om te wissen.

    Nul is een getal: "die dag bak ik dit deeg niet" is een geldige instelling
    en iets anders dan geen uitzondering hebben.
    """

    date = serializers.DateField()
    kilos = serializers.DecimalField(
        max_digits=7, decimal_places=3, required=False, allow_null=True, min_value=0
    )
