"""Serializers voor de backoffice order-split endpoints.

Beide endpoints (``/orders/<id>/split/preview/`` en ``/orders/<id>/split/execute/``)
delen dezelfde input-shape: ``child_count`` (2-4), ``allocations`` (per
order-line een mapping child_index -> qty), en ``child_pickup_dates``
(per child een afhaaldatum). De business rules (allocatie <= beschikbaar,
pickup_date niet in verleden) zitten ook als fail-closed vangnet in
``OrderSplitService`` (ADR-0002 regel 2).

Tenant-isolatie loopt via ``self.context["request"].tenant`` plus de order-
lookup die de view al gedaan heeft. De serializer ontvangt de order via
``context["order"]`` zodat allocations-validatie de werkelijke line-quantities
kan checken zonder een extra tenant-onafhankelijke query.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.utils.translation import gettext as _
from rest_framework import serializers

from orders.models import Order, OrderLine


class SplitPreviewSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie-input voor ``/orders/<id>/split/preview/`` en ``/execute/``.

    Allocations-shape: ``{line_id (int): {child_index_1based (str): qty (int)}}``.
    DRF accepteert string-keys op DictField; we casten line_id naar int in
    ``validate(attrs)``.
    """

    child_count = serializers.IntegerField(min_value=2, max_value=4)
    allocations = serializers.DictField(
        child=serializers.DictField(child=serializers.IntegerField(min_value=0))
    )
    child_pickup_dates = serializers.DictField(child=serializers.DateField())

    def validate_child_pickup_dates(self, value: dict[str, date]) -> dict[str, date]:
        """Geen pickup-date in het verleden. Lege dict laten we door — cross-field
        check vangt 'mist data voor child X' op.
        """
        today = date.today()
        in_past = [child_key for child_key, d in value.items() if d < today]
        if in_past:
            raise serializers.ValidationError(
                _("Pickup-datum mag niet in het verleden liggen (child %(kinderen)s).")
                % {"kinderen": ", ".join(sorted(in_past))}
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        child_count = attrs["child_count"]
        pickup_dates = attrs["child_pickup_dates"]
        allocations_raw = attrs["allocations"]

        # Elke child heeft een eigen pickup_date.
        expected_keys = {str(i + 1) for i in range(child_count)}
        missing = expected_keys - set(pickup_dates.keys())
        if missing:
            raise serializers.ValidationError(
                {
                    "child_pickup_dates": (
                        _("Mist pickup-datum voor child: %(kinderen)s.")
                        % {"kinderen": ", ".join(sorted(missing))}
                    )
                }
            )

        # Cast line_id string-keys naar int (DictField geeft strings terug).
        try:
            allocations_int: dict[int, dict[str, int]] = {
                int(line_id_str): dict(child_allocs)
                for line_id_str, child_allocs in allocations_raw.items()
            }
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError(
                {"allocations": _("line_id moet een geheel getal zijn.")}
            ) from exc

        order = self.context.get("order")
        request = self.context.get("request")
        if order is None or request is None:
            raise serializers.ValidationError(
                "Serializer-context mist 'order' of 'request' — view-bug."
            )

        # Tenant-gescoped line-lookup: alleen lines die bij DEZE order horen,
        # die zelf al via for_tenant() is opgehaald in de view.
        tenant = request.tenant
        order_lines = {
            line.id: line for line in OrderLine.objects.filter(order=order, order__tenant=tenant)
        }
        unknown_line_ids = set(allocations_int.keys()) - set(order_lines.keys())
        if unknown_line_ids:
            raise serializers.ValidationError(
                {
                    "allocations": (
                        _("Line-id(s) horen niet bij deze order: %(ids)s.")
                        % {"ids": ", ".join(str(i) for i in sorted(unknown_line_ids))}
                    )
                }
            )

        # Allocatie-totaal per line <= beschikbare quantity.
        line_overflow_errors: dict[str, str] = {}
        for line_id, child_allocs in allocations_int.items():
            line = order_lines[line_id]
            try:
                total_allocated = sum(int(q) for q in child_allocs.values())
            except (TypeError, ValueError):
                line_overflow_errors[str(line_id)] = _("Hoeveelheid moet een geheel getal zijn.")
                continue
            if total_allocated > line.quantity:
                line_overflow_errors[str(line_id)] = _(
                    "Totaal toegewezen (%(totaal)s) overschrijdt "
                    "beschikbare hoeveelheid (%(max)s)."
                ) % {"totaal": total_allocated, "max": line.quantity}
        if line_overflow_errors:
            raise serializers.ValidationError({"allocations": line_overflow_errors})

        # Minstens één regel allocatie > 0.
        has_any = any(
            sum(int(q) for q in child_allocs.values()) > 0
            for child_allocs in allocations_int.values()
        )
        if not has_any:
            raise serializers.ValidationError(
                _("Minstens één orderregel moet toegewezen worden aan een nieuwe bestelling.")
            )

        # Vervang de string-keyed allocations door int-keyed voor de service.
        attrs["allocations"] = allocations_int
        # child_pickup_dates: service verwacht dict[str, str|None] ipv date-objects.
        attrs["child_pickup_dates"] = {k: v.isoformat() for k, v in pickup_dates.items()}
        return attrs


class SplitExecuteSerializer(SplitPreviewSerializer):
    """Identieke input-shape als de preview. Aparte class voor expliciete intent
    en toekomstige uitbreiding (idempotency-key e.d.).
    """


def get_split_serializer_context(request: Any, order: Order) -> dict[str, Any]:
    """Bouwt de standaard serializer-context voor split-endpoints.

    Hou view-code DRY en garandeert dat zowel 'request' als 'order' altijd
    aanwezig zijn (de serializer.validate() faalt anders met een duidelijke
    fout).
    """
    return {"request": request, "order": order}


def flatten_drf_errors_for_js(errors: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """Maak DRF-style serializer.errors klant-leesbaar voor de bestaande JS.

    DRF geeft ``{fieldname: [...] | {nested: ...}}``. We splitsen "globale" en
    line-specifieke fouten zodat ``result.errors`` (lijst) en ``result.line_errors``
    (dict line_id -> string) dezelfde shape blijven hebben als de service-output.
    De UI-laag (`static/js/order-detail.js`) verwacht die shape al — geen
    JS-aanpassing nodig.
    """
    flat_errors: list[str] = []
    line_errors: dict[str, str] = {}
    for field, val in errors.items():
        if field == "allocations" and isinstance(val, dict):
            for line_id, msg in val.items():
                line_errors[str(line_id)] = (
                    msg if isinstance(msg, str) else "; ".join(str(m) for m in msg)
                )
            continue
        if isinstance(val, list):
            flat_errors.extend(str(m) for m in val)
        elif isinstance(val, dict):
            flat_errors.append(f"{field}: {val}")
        else:
            flat_errors.append(str(val))
    return flat_errors, line_errors
