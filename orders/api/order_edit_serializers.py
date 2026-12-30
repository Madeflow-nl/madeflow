"""DRF serializers voor klant-edit-acties (COMMIT_15).

Single-field validatie (datum geldig, niet in verleden) plus business-rule
checks (cutoff niet verstreken, capacity-delta op nieuwe datum). De
service-laag heeft dezelfde checks als fail-closed vangnet (ADR-0002 regel 2).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext
from rest_framework import serializers

from core.constants import MAX_LINES_PER_ORDER, MAX_QUANTITY_PER_LINE
from orders.models import PickupLocation
from orders.services.available_dates import is_pickup_date_available
from orders.services.capacity import validate_capacity_delta
from orders.services.cutoff import is_cutoff_passed
from orders.services.order_edit import NON_EDITABLE_STATUSES
from orders.services.order_slot_edit import validate_pickup_destination
from pricing.services import get_effective_cutoff
from products.models import Product


def _weiger_split_parent(order: Any) -> None:
    """Weiger de moeder van een gesplitste bestelling, met een leesbare reden.

    De kinderen zijn de echte bestellingen; de parent staat er als spoor
    (``docs/reference/ORDER_SPLIT_INVARIANTS.md``). De service weigert hem ook
    (``OrderEditService.can_edit``); deze buitendeur maakt er een nette 400 van
    in plaats van een harde fout.
    """
    if getattr(order, "is_split_parent", False):
        raise serializers.ValidationError(
            gettext("Deze bestelling is opgesplitst. Wijzig de losse deelbestellingen.")
        )


class PickupDateUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie van een verzoek tot pickup-datum-wijziging.

    Context vereist: ``order`` (de huidige Order-instance) en ``tenant``.
    """

    pickup_date = serializers.DateField()

    def validate_pickup_date(self, value: date) -> date:
        today = timezone.localdate()
        if value < today:
            raise serializers.ValidationError(gettext("Datum mag niet in het verleden liggen."))
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        order = self.context["order"]
        tenant = self.context["tenant"]
        new_date = attrs["pickup_date"]

        _weiger_split_parent(order)
        if order.status in NON_EDITABLE_STATUSES:
            raise serializers.ValidationError(
                gettext("Deze bestelling kan niet meer gewijzigd worden.")
            )
        if order.has_pending_modification:
            raise serializers.ValidationError(
                gettext(
                    "Er loopt een betaling voor een eerdere wijziging. Wacht tot die afgerond is."
                )
            )
        now = timezone.now()
        cutoff = get_effective_cutoff(tenant)
        if is_cutoff_passed(order.pickup_date, now, cutoff.cutoff_time, cutoff.order_cutoff_days):
            raise serializers.ValidationError(
                gettext("De wijzigingstermijn voor deze bestelling is verstreken.")
            )

        # Locatie-open_days check via available_dates-helper
        location = order.pickup_location
        if location is not None and not is_pickup_date_available(
            new_date, location, tenant, cutoff.cutoff_time, cutoff.order_cutoff_days
        ):
            raise serializers.ValidationError(
                {"pickup_date": gettext("Deze datum is niet beschikbaar voor afhalen.")}
            )

        # Geen tweede levering van dezelfde vaste bestelling op die dag; de
        # service herhaalt dit fail-closed.
        from recurring_orders.services.order_link import (
            andere_levering_op,
            dubbele_levering_melding,
        )

        ander = andere_levering_op(order, new_date)
        if ander is not None:
            raise serializers.ValidationError(
                {"pickup_date": dubbele_levering_melding(ander, new_date)}
            )

        # Capacity-delta op nieuwe datum (zelfde regels die service-laag ook draait)
        current_lines: list[tuple[int, int]] = [
            (line.product_id, line.quantity) for line in order.lines.all()
        ]
        try:
            validate_capacity_delta(order, current_lines, new_pickup_date=new_date)
            if new_date != order.fulfilment_date and order.fulfilment_type != "delivery":
                validate_pickup_destination(
                    order,
                    tenant=tenant,
                    location=location,
                    pickup_date=new_date,
                    slot_start=order.pickup_time_start,
                )
        except ValueError as exc:
            raise serializers.ValidationError({"pickup_date": str(exc)}) from exc

        return attrs


class _LineInputSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén regel: product + qty. GEEN price-veld (fail-closed).

    Onbekende velden (unit_price, price, price_override) worden door DRF
    standaard genegeerd - we asserten dat expliciet in de tests.
    """

    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QUANTITY_PER_LINE)


class OrderLineUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Wijzig de complete set order-regels in één POST.

    `lines` = lijst van `{product_id, quantity}`. Bestaande regels die NIET in
    `lines` voorkomen worden verwijderd. Regels die nieuw zijn worden toegevoegd
    met prijs uit `resolve_price(product, customer.price_category)`.

    Context vereist: `order`, `tenant`.
    """

    lines = serializers.ListField(
        child=_LineInputSerializer(), allow_empty=True, max_length=MAX_LINES_PER_ORDER
    )
    send_confirmation_mail = serializers.BooleanField(required=False, default=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        order = self.context["order"]
        tenant = self.context["tenant"]
        new_lines: list[dict[str, Any]] = attrs["lines"]

        _weiger_split_parent(order)
        from gifts.services.order_policy import ensure_customer_lines_editable
        from orders.services.order_edit import OrderEditNotAllowed

        try:
            ensure_customer_lines_editable(
                order, [(int(line["product_id"]), int(line["quantity"])) for line in new_lines]
            )
        except OrderEditNotAllowed as exc:
            raise serializers.ValidationError(gettext(str(exc))) from exc
        if order.status in NON_EDITABLE_STATUSES:
            raise serializers.ValidationError(
                gettext("Deze bestelling kan niet meer gewijzigd worden.")
            )
        if order.has_pending_modification:
            raise serializers.ValidationError(
                gettext(
                    "Er loopt een betaling voor een eerdere wijziging. Wacht tot die afgerond is."
                )
            )
        now = timezone.now()
        cutoff = get_effective_cutoff(tenant)
        if is_cutoff_passed(order.pickup_date, now, cutoff.cutoff_time, cutoff.order_cutoff_days):
            raise serializers.ValidationError(
                gettext("De wijzigingstermijn voor deze bestelling is verstreken.")
            )

        # Product-tenant-isolatie: alle product_ids moeten tot deze tenant horen.
        product_ids = [int(line["product_id"]) for line in new_lines]
        if product_ids:
            valid_ids = set(
                Product.objects.for_tenant(tenant)
                .filter(id__in=product_ids, is_active=True)
                .values_list("id", flat=True)
            )
            for pid in product_ids:
                if pid not in valid_ids:
                    raise serializers.ValidationError(
                        {
                            "lines": gettext("Product %(id)s bestaat niet of is niet beschikbaar.")
                            % {"id": pid}
                        }
                    )

        # Cap-delta-check op huidige pickup-datum
        new_lines_tuples: list[tuple[int, int]] = [
            (int(line["product_id"]), int(line["quantity"])) for line in new_lines
        ]
        # Een cadeauproduct zet de klant er niet bij en niet hoger (spec 27).
        from gifts.services.order_policy import ensure_no_extra_gift_product

        try:
            ensure_no_extra_gift_product(order, new_lines_tuples)
        except ValueError as exc:
            raise serializers.ValidationError({"lines": str(exc)}) from exc
        # Dezelfde productregels als de checkout (B3): dag, besteltijd, workshops.
        from orders.services.product_rules import ensure_customer_edit_allowed

        try:
            ensure_customer_edit_allowed(order, new_lines_tuples)
        except ValueError as exc:
            raise serializers.ValidationError({"lines": str(exc)}) from exc
        try:
            validate_capacity_delta(order, new_lines_tuples)
        except ValueError as exc:
            raise serializers.ValidationError({"lines": str(exc)}) from exc

        return attrs


class LocationUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Wijzig pickup_location van een bestaande order.

    Context vereist: `order`, `tenant`.
    """

    pickup_location_id = serializers.IntegerField()
    send_confirmation_mail = serializers.BooleanField(required=False, default=True)

    def validate_pickup_location_id(self, value: int) -> int:
        tenant = self.context["tenant"]
        try:
            location = PickupLocation.objects.for_tenant(tenant).get(pk=value, is_active=True)
        except PickupLocation.DoesNotExist as exc:
            raise serializers.ValidationError(
                gettext("Locatie bestaat niet of is niet beschikbaar.")
            ) from exc
        # Cache de instance via instance-attribute zodat validate() hem kan oppakken
        self._location = location
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        order = self.context["order"]
        tenant = self.context["tenant"]

        _weiger_split_parent(order)
        if order.status in NON_EDITABLE_STATUSES:
            raise serializers.ValidationError(
                gettext("Deze bestelling kan niet meer gewijzigd worden.")
            )
        if order.has_pending_modification:
            raise serializers.ValidationError(
                gettext(
                    "Er loopt een betaling voor een eerdere wijziging. Wacht tot die afgerond is."
                )
            )
        now = timezone.now()
        cutoff = get_effective_cutoff(tenant)
        if is_cutoff_passed(order.pickup_date, now, cutoff.cutoff_time, cutoff.order_cutoff_days):
            raise serializers.ValidationError(
                gettext("De wijzigingstermijn voor deze bestelling is verstreken.")
            )

        location = getattr(self, "_location", None)
        if location is None:
            # Defensive: validate_pickup_location_id had moeten zetten.
            raise serializers.ValidationError(gettext("Locatie ontbreekt."))

        if not is_pickup_date_available(
            order.pickup_date, location, tenant, cutoff.cutoff_time, cutoff.order_cutoff_days
        ):
            raise serializers.ValidationError(
                {
                    "pickup_location_id": gettext(
                        "Deze locatie is niet open op de huidige pickup-datum. "
                        "Kies eerst een andere datum, dan kun je de locatie wijzigen."
                    )
                }
            )

        current_lines: list[tuple[int, int]] = [
            (line.product_id, line.quantity) for line in order.lines.all()
        ]
        try:
            validate_capacity_delta(order, current_lines)
            if location.pk != order.pickup_location_id:
                validate_pickup_destination(
                    order,
                    tenant=tenant,
                    location=location,
                    pickup_date=order.pickup_date,
                    slot_start=order.pickup_time_start,
                )
        except ValueError as exc:
            raise serializers.ValidationError({"pickup_location_id": str(exc)}) from exc

        attrs["_location"] = location
        return attrs
