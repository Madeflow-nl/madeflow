"""Shop edit-pagina voor losse orders (COMMIT_14).

Pagina-shell met 4 states. Echte mutatie-acties komen in COMMIT_15-17.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from accounts.utils import get_customer_account
from orders.models import Order
from orders.services.order_edit import NON_EDITABLE_STATUSES
from orders.services.shipping_address import shipping_address_lines
from recurring_orders.services.levering import levering_te_wijzigen, wijzigen_tot_voor
from recurring_orders.services.self_start import evaluate_recurring_start, reden_in_taal
from shop.services.klant_status import moment_tekst_taal


def _initial_lines(order: Any, line_qs: Any) -> list[dict[str, Any]]:
    """De regels voor het wijzigscherm; ``vast`` = geen knoppen (de server beheert ze).

    Vast zijn bezorgkosten en toeslag, en de cadeauregel van een cadeauorder.
    """
    from gifts.services.order_policy import gift_line_ids

    cadeauregels = gift_line_ids(order)
    return [
        {
            "product_id": line.product_id,
            "name": line.product.name,
            "quantity": line.quantity,
            "unit_price_eur": str(line.unit_price_incl_vat),
            "image_url": line.product.image_small_url or "",
            "vast": line.product.is_shipping_fee or line.pk in cadeauregels,
        }
        for line in line_qs
    ]


@login_required(login_url="/account/login/")
def shop_order_edit(request: HttpRequest, order_id: int) -> HttpResponse:
    """Shop edit-pagina voor losse order van ingelogde klant.

    Vier states: editable, beyond-cutoff, non-editable status, pending-modification.
    Skelet (COMMIT_14) - knoppen zijn placeholders, echte acties komen COMMIT_15-17.

    Permissie: elke ingelogde klant met een actief account voor deze tenant +
    customer mag editen. `allows_on_account` is een B2B-betaalmethode-flag en
    is NIET vereist voor self-service-edit (was eerder oneigenlijk gekoppeld).
    """
    account = get_customer_account(request)
    if account is None:
        raise Http404("Pagina niet beschikbaar.")

    tenant = getattr(request, "tenant", None)
    if tenant is None or account.tenant_id != tenant.id:
        raise Http404("Geen toegang.")

    order = get_object_or_404(
        Order.objects.for_tenant(tenant)
        .filter(customer=account.customer)
        .select_related("pickup_location"),
        pk=order_id,
    )

    # Eén deadline voor de klant: de strengste van bakkerij en klant op de afhaal-
    # of bezorgdag (`wijzigen_tot_voor`), dezelfde als Mijn herhalingen en de API.
    now = timezone.now()
    editable = levering_te_wijzigen(order, now)
    has_pending = order.has_pending_modification
    non_editable_status = order.status in NON_EDITABLE_STATUSES
    wijzigen_tot = wijzigen_tot_voor(order)
    beyond_cutoff = (
        not non_editable_status
        and not has_pending
        and wijzigen_tot is not None
        and now >= wijzigen_tot
    )

    line_qs = order.lines.select_related("product").all()
    initial_lines = _initial_lines(order, line_qs)
    from orders.models import PickupLocation

    locations = list(
        PickupLocation.objects.for_tenant(tenant).bookable_on(timezone.localdate()).order_by("name")
    )
    is_recurring = getattr(order, "schedule_link", None) is not None

    # Read-only states (non_editable_status of beyond_cutoff): bouw reorder-data
    # zodat de klant kan zien wat er besteld was en direct kan herhalen/auto-
    # herhalen vanaf dezelfde pagina (in plaats van een dead-end met alleen
    # banner + Terug-knop).
    reorder_cart_items: list[dict[str, Any]] = []
    reorder_skipped_count = 0
    reorder_element_id = ""
    if non_editable_status or beyond_cutoff:
        from shop.services.reorder import build_cart_items_from_order

        reorder_cart_items, reorder_skipped_count = build_cart_items_from_order(order)
        reorder_element_id = f"reorder-items-data-{order.id}"

    # Mag deze klant zichzelf op automatische incasso zetten? Zelfde bron als de
    # backoffice en de instellingen-card, zodat de knop nooit iets aanbiedt wat
    # de serializer daarna weigert. De uitkomst is per uur gecachet.
    from recurring_orders.services.mandate import direct_debit_refusal_reason

    # Kost deze bestelling de klant echt niets (100% korting, afhalen, bedrag nul), dan
    # geen incasso (nul euro is niet te bevestigen) maar "Niets te betalen" in de modal;
    # de afspraak gaat op rekening (self_start.nulpad_voor_bestelling).
    from recurring_orders.services.self_start import nulpad_voor_bestelling

    niets_te_betalen = nulpad_voor_bestelling(account, order)
    direct_debit_reason = direct_debit_refusal_reason(tenant, order.customer)
    direct_debit_available = direct_debit_reason is None and not niets_te_betalen

    # Zelf een vaste bestelling starten kan langs twee wegen: je koopt al op
    # rekening, of je zet hem op automatische incasso. Bij een bezorging komen
    # daar het bezorgadres en het verzendkostenproduct bij. De voorwaarde staat
    # één keer (`self_start.evaluate_recurring_start`), zodat de knop op de lijst
    # en op deze pagina niet uit elkaar kunnen lopen; alleen "deze bestelling is
    # al een herhaling" komt er hier per bestelling bij.
    poort = evaluate_recurring_start(tenant, order.customer, account, order=order)
    # Cadeauorder (spec 27): geen vaste bestelling van maken. De producten zitten
    # vast, behalve bij een betaalde cadeauorder: dan alleen de cadeauregel.
    from gifts.services.order_policy import customer_gift_locked, order_has_gift

    gift_locked = customer_gift_locked(order)
    can_start_recurring = poort.allowed and not is_recurring and not order_has_gift(order)
    recurring_blocked_reason = "" if is_recurring else reden_in_taal(poort.reason)

    # De vier regels die de klant leest voor hij ja zegt. Alleen opbouwen als de
    # knop er ook echt staat: het bedrag wordt live doorgerekend, en dat is een
    # prijs-lookup per regel die je niet doet voor een blok dat niemand ziet.
    recurring_explain = None
    rekening_ritme = ""
    recurring_start_voorstel = ""
    if can_start_recurring:
        from recurring_orders.services.explain import build_recurring_explain
        from recurring_orders.services.mandate_overview import build_order_overview

        recurring_explain = build_recurring_explain(build_order_overview(order, order.customer))
        from notifications.context.factuurritme import factuurritme

        rekening_ritme = factuurritme(order.customer, incasso=False)
        # De eerste dag die echt kan (afhaalpunt open, producten te krijgen), liefst
        # op de weekdag van deze bestelling; de modal begint daar (E2E Fase B).
        recurring_start_voorstel = _start_voorstel(order)

    # Bij een bezorging staat er geen afhaalpunt-kiezer maar een leesbaar
    # adresblok. De regels komen uit dezelfde bron als de bestelling zelf, zodat
    # het scherm nooit een ander adres toont dan waar de bezorging heen gaat.
    is_bezorging = order.fulfilment_type == "delivery"
    bezorgregels = (
        shipping_address_lines(order.get_effective_shipping_address()) if is_bezorging else []
    )

    context = {
        "order": order,
        "is_bezorging": is_bezorging,
        # Per post: de productkiezer laat vers brood weg; anders staat alles erin.
        "per_post": bool(order.shipping_method),
        "bezorgregels": bezorgregels,
        "editable": editable,
        "gift_locked": gift_locked,
        "has_pending": has_pending,
        "beyond_cutoff": beyond_cutoff,
        "wijzigen_tot_tekst": moment_tekst_taal(wijzigen_tot) if wijzigen_tot else "",
        "non_editable_status": non_editable_status,
        "lines": list(line_qs),
        "initial_lines": initial_lines,
        "pickup_locations": locations,
        "customer_account": account,
        "is_recurring": is_recurring,
        # COMMIT_22: een bestelling uit de vaste bestelling wijzigt alleen deze levering.
        "alleen_deze_dag": _kort_dag(order) if is_recurring else "",
        "direct_debit_available": direct_debit_available,
        "niets_te_betalen": niets_te_betalen,
        "can_start_recurring": can_start_recurring,
        "recurring_blocked_reason": recurring_blocked_reason,
        "recurring_explain": recurring_explain,
        "recurring_start_voorstel": recurring_start_voorstel,
        "rekening_ritme": rekening_ritme,
        "open_recurring_modal": ("herhalen" in request.GET and request.GET["herhalen"] == "1"),
        "reorder_cart_items": reorder_cart_items,
        "reorder_skipped_count": reorder_skipped_count,
        "reorder_element_id": reorder_element_id,
    }
    return render(request, "shop/account/order_edit.html", context)


#: Korte dag per taal (zoals `klant_status._MOMENT_FORMAAT` zonder tijd); NL blijft "za 10 okt".
_KORTE_DAG = {"en": "D j M", "de": "D j. M", "fr": "D j b"}


def _kort_dag(order: Order) -> str:
    """Leverdag als "za 10 okt" (EN "Sat 10 Oct") in de actieve taal, voor de banner
    "Dit geldt alleen voor ..."; leeg zonder dag."""
    from django.utils import formats, translation

    from orders.services.order_classification import effective_fulfilment_date

    dag = effective_fulfilment_date(order)
    if dag is None:
        return ""
    formaat = _KORTE_DAG.get(translation.get_language() or "nl")
    if formaat is not None:
        return str(formats.date_format(dag, formaat))
    with translation.override("nl"):
        return str(formats.date_format(dag, "D j b"))


def _start_voorstel(order: Order) -> str:
    """Eerste dag (ISO) waarop een vaste bestelling uit deze bestelling kan beginnen, of "".

    Na morgen en na de leverdag van de bestelling zelf (de service eist dat), zelfde
    toets als `create_schedule` (`eerste_dag.voorstel_eerste_dag`).
    """
    from datetime import timedelta

    from orders.services.order_classification import effective_fulfilment_date
    from recurring_orders.services.eerste_dag import voorstel_eerste_dag

    vanaf = timezone.localdate() + timedelta(days=1)
    bron = effective_fulfilment_date(order)
    if bron is not None and bron >= vanaf:
        vanaf = bron + timedelta(days=1)
    dag = voorstel_eerste_dag(order, vanaf)
    return dag.isoformat() if dag is not None else ""
