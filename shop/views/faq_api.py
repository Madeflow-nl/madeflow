"""JSON API endpoints for FAQ management in settings.

Input-validatie loopt via DRF Serializers in shop/serializers.py
(CLAUDE.md regel: geen data.get() voor user input).
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.mixins import role_required
from shop.models import FaqItem
from shop.serializers import FaqItemSerializer, FaqReorderSerializer, FaqToggleSerializer


def _parse_json(request: HttpRequest) -> tuple[dict[str, Any] | None, JsonResponse | None]:
    """Parse JSON body. Geeft (data, None) of (None, 400-response)."""
    try:
        return json.loads(request.body), None
    except (json.JSONDecodeError, ValueError):
        return None, JsonResponse({"error": gettext("Ongeldige JSON.")}, status=400)


def _first_error(errors: dict[str, Any]) -> str:
    """Pak eerste validatiefout uit serializer.errors als platte string voor de UI."""
    for _field, msgs in errors.items():
        if isinstance(msgs, list) and msgs:
            return str(msgs[0])
        return str(msgs)
    return gettext("Validatiefout.")


@require_GET
def faq_order_page(request: HttpRequest) -> JsonResponse:
    """Return active FAQ items marked for the order page (public, no auth)."""
    from shop.services.translated_content import faq_teksten

    tenant = request.tenant  # type: ignore[attr-defined]
    items = list(
        FaqItem.tenant_objects.for_tenant(tenant)
        .filter(is_active=True, show_on_order_page=True)
        .order_by("sort_order", "created_at")
    )
    # Vraag en antwoord in de taal van de bezoeker; `language` noemt de echte taal.
    texts = faq_teksten(tenant=tenant, language=request.LANGUAGE_CODE, items=items)
    rows = [
        {
            "question": texts[(item.pk, "question")].text,
            "answer": texts[(item.pk, "answer")].text,
            "language": texts[(item.pk, "question")].language,
        }
        for item in items
    ]
    return JsonResponse(rows, safe=False)


@login_required(login_url="/login/")
@role_required("owner")
@require_GET
def faq_list(request: HttpRequest) -> JsonResponse:
    """Return all FAQ items for the current tenant, ordered."""
    tenant = request.tenant  # type: ignore[attr-defined]
    items = FaqItem.tenant_objects.for_tenant(tenant).values(
        "id", "question", "answer", "sort_order", "is_active", "show_on_order_page"
    )
    return JsonResponse({"items": list(items)})


@login_required(login_url="/login/")
@role_required("owner")
@require_POST
def faq_create(request: HttpRequest) -> JsonResponse:
    """Create a new FAQ item."""
    tenant = request.tenant  # type: ignore[attr-defined]
    data, err = _parse_json(request)
    if err is not None:
        return err

    serializer = FaqItemSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    validated = serializer.validated_data

    max_order = (
        FaqItem.tenant_objects.for_tenant(tenant)
        .order_by("-sort_order")
        .values_list("sort_order", flat=True)
        .first()
        or 0
    )

    item = FaqItem.objects.create(
        tenant=tenant,
        question=validated["question"],
        answer=validated.get("answer", ""),
        sort_order=max_order + 1,
        is_active=validated.get("is_active", True),
        show_on_order_page=validated.get("show_on_order_page", False),
    )
    return JsonResponse(FaqItemSerializer(item).data, status=201)


@login_required(login_url="/login/")
@role_required("owner")
@require_http_methods(["PUT"])
def faq_update(request: HttpRequest, pk: int) -> JsonResponse:
    """Update an existing FAQ item."""
    tenant = request.tenant  # type: ignore[attr-defined]
    item = FaqItem.tenant_objects.for_tenant(tenant).filter(pk=pk).first()
    if item is None:
        return JsonResponse({"error": gettext("Item niet gevonden.")}, status=404)

    data, err = _parse_json(request)
    if err is not None:
        return err

    serializer = FaqItemSerializer(item, data=data, partial=True)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    serializer.save()
    return JsonResponse(serializer.data)


@login_required(login_url="/login/")
@role_required("owner")
@require_http_methods(["DELETE"])
def faq_delete(request: HttpRequest, pk: int) -> JsonResponse:
    """Delete a FAQ item."""
    tenant = request.tenant  # type: ignore[attr-defined]
    deleted, _ = FaqItem.tenant_objects.for_tenant(tenant).filter(pk=pk).delete()
    if not deleted:
        return JsonResponse({"error": gettext("Item niet gevonden.")}, status=404)
    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required("owner")
@require_POST
def faq_reorder(request: HttpRequest) -> JsonResponse:
    """Reorder FAQ items. Expects {"ids": [3, 1, 2]}."""
    tenant = request.tenant  # type: ignore[attr-defined]
    data, err = _parse_json(request)
    if err is not None:
        return err

    serializer = FaqReorderSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    ids: list[int] = serializer.validated_data["ids"]

    items = {item.pk: item for item in FaqItem.tenant_objects.for_tenant(tenant).filter(pk__in=ids)}

    to_update = []
    for order, item_id in enumerate(ids):
        item = items.get(item_id)
        if item is not None and item.sort_order != order:
            item.sort_order = order
            to_update.append(item)

    if to_update:
        with transaction.atomic():
            FaqItem.objects.bulk_update(to_update, ["sort_order"])

    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required("owner")
@require_http_methods(["GET", "POST"])
def faq_toggle(request: HttpRequest) -> JsonResponse:
    """Get or set the show_faq toggle on the tenant."""
    from core.models import Tenant

    tenant: Tenant = request.tenant  # type: ignore[attr-defined]

    if request.method == "POST":
        data, err = _parse_json(request)
        if err is not None:
            return err

        serializer = FaqToggleSerializer(data=data)
        if not serializer.is_valid():
            return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

        tenant.show_faq = serializer.validated_data["show_faq"]
        Tenant.objects.filter(pk=tenant.pk).update(show_faq=tenant.show_faq)

    return JsonResponse({"show_faq": tenant.show_faq})
