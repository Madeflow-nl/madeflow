"""Orders views — JSON API for the orders list page."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_order_list import OrderListParametersForm
from orders.forms_verzenden import PerPostFilterForm
from orders.services.order_list_context import build_order_list_context, select_order_list_page
from orders.services.order_list_payload import build_order_list_item

from .helpers import _build_order_queryset, _get_order_customer_label

if TYPE_CHECKING:
    from orders.models import OrderLine


def _pickup_line_payload(line: OrderLine) -> dict[str, Any]:
    """Eén regel voor de afhaal-/orderlijst-payload.

    None-veilig: een vrije regel (product=None) toont `line_description` als naam en
    een leeg plaatje. De prijs komt uit de stored snapshot (`display_total_incl_vat`).
    """
    product = line.product
    parent = product.parent if product else None
    # Variant-foto: variant heeft geen eigen foto -> terugval op het hoofdproduct.
    if product and product.image:
        image_url = product.image.url
    elif parent and parent.image:
        image_url = parent.image.url
    else:
        image_url = ""
    return {
        # id: nodig voor de kassa-edit - de stepper/verwijder POST't {line_id, quantity}.
        "id": line.id,
        "name": product.name if product else (line.line_description or ""),
        "variant_name": product.variant_name if product else "",
        "image_url": image_url,
        "quantity": line.quantity,
        "options": [opt.get("name", "") for opt in (line.selected_options or [])],
        "custom_text": line.custom_text or "",
        "line_price_display": f"{line.display_total_incl_vat:.2f}",
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def order_list_api(request: HttpRequest) -> JsonResponse:
    """
    JSON API for the orders list page (consumed by createListController).

    Query params: tab, search, sort, order, limit, offset, from, to,
                  status, pickup_location, show_all, filter.
    Response: { items: [...], counts: {...}, total: N }
    """

    # --- Special filter: action_required (Admin sidebar link) + cod_ready_overdue ---
    # Gesloten enum gematcht tegen bekende filter-namen; onbekende waarde -> genegeerd.
    parameters = OrderListParametersForm(request.GET)
    parameters.is_valid()  # Onbekende keuzes vallen per veld terug, overige velden blijven geldig.
    action_filter = parameters.cleaned_data.get("filter", "")
    # "Wacht op actie"-filters kijken naar orders die aandacht vragen ongeacht
    # datum: cod_ready_overdue (afhaaldag voorbij) en action_required (klaar voor
    # verzending / mislukte betaling / openstaande factuur). Laat de queryset-
    # builder dan het standaard week-venster [vandaag..zondag] overslaan, anders
    # verbergt het venster juist de orders waar de filter op mikt (balk/link
    # blijft staan maar de klik toont niks).
    # Zoeken kijkt altijd door alle periodes (productowner, 29 nov 2026): het weekvenster
    # is er voor het bekijken, niet voor het zoeken.
    window_independent = action_filter in (
        "cod_ready_overdue",
        "action_required",
        "per_post",
    ) or bool(parameters.cleaned_data["search"])
    orders_qs, _, _ = _build_order_queryset(request, window_independent_filter=window_independent)
    selected = select_order_list_page(
        orders_qs,
        tenant=request.tenant,  # type: ignore[attr-defined]
        action_filter=action_filter,
        per_post_step=PerPostFilterForm(request.GET).gekozen_stap(),
        tab=parameters.cleaned_data.get("tab", ""),
        search=parameters.cleaned_data["search"],
        limit=parameters.cleaned_data["limit"],
        offset=parameters.cleaned_data["offset"],
    )
    page = selected.orders
    context = build_order_list_context(page, tenant=request.tenant)  # type: ignore[attr-defined]
    items = []
    unseen_pks: list[int] = []
    for order in page:
        if not order.is_seen:
            unseen_pks.append(order.pk)
        items.append(
            build_order_list_item(
                order,
                customer_label=_get_order_customer_label(order),
                lines=[_pickup_line_payload(line) for line in order.lines.all()],
                slot_lookup=context.slot_lookup,
                slots_enabled=context.slots_enabled,
                split_position=context.split_positions.get(order.pk, (None, None)),
                shipping=context.shipping.get(order.pk),
                custom_text_summary=context.custom_text.get(order.pk, ""),
                has_custom_text=order.pk in context.custom_text,
            )
        )

    # Markeer de getoonde bestellingen als gezien zodra de bestellingen-LIJST ze
    # toont (mark_seen=1; alleen order_list.html stuurt dit mee, de kassa-views
    # afhalen/geschiedenis niet). is_seen staat in de response al geserialiseerd,
    # dus de dot/accent verschijnt dit keer nog en is de volgende keer weg.
    # Bewust geen log_activity: automatisch neveneffect van bekijken, geen actie.
    # De Form bewaart sleutel-aanwezigheid, inclusief mark_seen=0 of een lege waarde.
    if parameters.mark_seen and unseen_pks:
        from orders.models import Order

        Order.objects.for_tenant(request.tenant).filter(  # type: ignore[attr-defined]
            pk__in=unseen_pks
        ).update(is_seen=True)

    return JsonResponse({"items": items, "counts": selected.counts, "total": selected.total})
