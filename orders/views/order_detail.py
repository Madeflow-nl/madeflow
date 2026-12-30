"""Orders views: detail and status views."""

from __future__ import annotations

from datetime import date
from typing import Any
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from accounts.utils import account_for_customer
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from integrations.services.zending_label import zending_blok
from orders.forms import (
    BulkStatusUpdateForm,
    OrderDetailEditForm,
    OrderStatusUpdateForm,
    PickupSlotOptionsForm,
    TochDatumForm,
)
from orders.models import Order, PickupLocation
from orders.services.order_detail_context import (
    build_order_detail_status,
    is_status_revert,
    load_order_detail_logs,
    load_order_detail_pickup,
    load_order_detail_split,
)
from orders.services.order_detail_edit import (
    OrderDetailChanges,
    OrderDetailEditResult,
    apply_order_detail_changes,
)
from orders.services.order_payment_link_opnieuw import betaalverzoek_context
from orders.services.order_status import (
    InvalidTransitionError,
    OrderStatusService,
)
from orders.services.slot_display import build_slot_lookup, build_slot_options
from orders.services.status_track import status_naam
from orders.views.order_settlement import settlement_context
from recurring_orders.services.betaalwijze_afspraak import BAKKER_KEUZES
from recurring_orders.services.mandate import direct_debit_refusal_reason
from recurring_orders.services.self_start import fulfilment_refusal_reason, reden_in_taal

from ._herroeping_kaart import herroeping_kaarten
from .order_delete import kan_bestelling_verwijderen
from .order_detail_query import order_audit_logs, order_detail_queryset

logger = get_logger(__name__)


def _retourcode_mogelijk(order: Any) -> bool:
    """Kaart "Gratis retour sturen": zelfde poort als aanmelden (verstuurd via een koppeling)."""
    from orders.services.retour_aanmelden import RETOUR_ORDERSTATUSSEN, via_vervoerder_verstuurd

    if not order.shipping_method or order.status not in RETOUR_ORDERSTATUSSEN:
        return False
    return via_vervoerder_verstuurd(order)


def _retour_kaarten(tenant: Any, order: Any) -> list[dict[str, Any]]:
    """Per retour de kaartdata; een formulier alleen als er iets te ontvangen valt."""
    from integrations.services.retour_zending import label_opnieuw_mogelijk
    from orders.forms_retour import RetourOntvangenForm
    from orders.services.retour_ontvangen import ONTVANGBAAR, retouren_bij_order

    if not order.shipping_method:
        return []
    return [
        {
            "retour": retour,
            "form": RetourOntvangenForm(retour=retour) if retour.status in ONTVANGBAAR else None,
            "label_opnieuw": label_opnieuw_mogelijk(retour),
        }
        for retour in retouren_bij_order(tenant, order)
    ]


def _fulfilment_labels(order: Order) -> tuple[str, str]:
    """Meldingsteksten voor de datum-edit: (datum-label, gegevens-label).

    Bezorg-orders praten over "Bezorgdatum"/"Bezorggegevens", al het andere
    over "Afhaaldatum"/"Afhaalgegevens". Buiten de view gehouden zodat de toch
    al complexe POST-handler er geen extra vertakkingen bij krijgt (radon).
    """
    if order.is_intern:
        return _("Bakdag"), _("Bakdag")
    if order.fulfilment_type == "delivery":
        return _("Bezorgdatum"), _("Bezorggegevens")
    return _("Afhaaldatum"), _("Afhaalgegevens")


def _meld_wijziging(
    request: HttpRequest,
    order: Order,
    result: OrderDetailEditResult,
    kind_label: str,
    *,
    is_intern: bool,
) -> None:
    """De melding na een datum- of locatiewijziging; buiten de view gehouden (radon)."""
    if result.changed:
        soort = {"soort": kind_label}
        if result.date_mail_sent:
            if order.fulfilment_type == "delivery":
                tekst = _(
                    "%(soort)s bijgewerkt. De klant is per mail geïnformeerd over de nieuwe bezorgdatum."
                )
            else:
                tekst = _(
                    "%(soort)s bijgewerkt. De klant is per mail geïnformeerd over de nieuwe afhaaldatum."
                )
            messages.success(request, tekst % soort)
        elif result.location_mail_sent:
            messages.success(
                request,
                _(
                    "%(soort)s bijgewerkt. De klant is per mail geïnformeerd over de nieuwe afhaallocatie."
                )
                % soort,
            )
        elif result.date_mail_suppressed and not is_intern:
            messages.success(
                request,
                _("%(soort)s bijgewerkt. Er is geen mail naar de klant gestuurd.") % soort,
            )
        else:
            messages.success(request, _("%(soort)s bijgewerkt.") % soort)
    else:
        messages.info(request, _("Geen wijzigingen."))


def _recurring_blocked_reason(tenant: Any, order: Order) -> str:
    """Waarom kan deze bestelling niet automatisch terugkomen? Leeg = hij kan.

    De backoffice stelt alleen de fulfilment-vraag: de bakker mag een afspraak
    maken voor een klant zonder webshop-account.

    De account-lookup gebeurt alleen bij een bezorging, want alleen daar telt de
    fulfilment-cascade mee. Een afhaal- of toonbankbestelling kost zo geen enkele
    extra query op de orderdetail, en het querybudget van die pagina blijft staan
    (`orders/tests_order_detail_cohesie.py`).
    """
    if not order.customer_id:
        return ""
    account = account_for_customer(order.customer) if order.fulfilment_type == "delivery" else None
    return reden_in_taal(fulfilment_refusal_reason(tenant, order.customer, account, order=order))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def order_detail(request: HttpRequest, order_id: int) -> HttpResponse:
    """
    Order detail view showing pickup_date and pickup_location prominently.

    Supports POST to update pickup_date.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(order_detail_queryset(tenant), id=order_id)

    # Mark as seen (single UPDATE, no extra query if already seen)
    if not order.is_seen:
        # tenant-unscoped: pk van tenant-gescoopt (404-guarded) order
        Order.objects.filter(pk=order.pk, is_seen=False).update(is_seen=True)
        order.is_seen = True  # update in-memory object too

    # Handle POST: update pickup_date and/or pickup_location
    if request.method == "POST":
        edit_form = OrderDetailEditForm(request.POST, tenant=tenant, order=order)
        if not edit_form.is_valid():
            for errors in edit_form.errors.values():
                messages.error(request, str(errors[0]))
            return redirect("orders:detail", order_id=order_id)

        d = edit_form.cleaned_data
        is_intern = order.is_intern
        date_label, kind_label = _fulfilment_labels(order)
        new_date = d.get("pickup_date")
        if new_date is None and "pickup_date" in request.POST:
            messages.error(request, _("%(datum)s is verplicht.") % {"datum": date_label})
            return redirect("orders:detail", order_id=order_id)
        if new_date and new_date < date.today():
            messages.error(
                request, _("%(datum)s mag niet in het verleden liggen.") % {"datum": date_label}
            )
            return redirect("orders:detail", order_id=order_id)
        result = apply_order_detail_changes(
            order,
            OrderDetailChanges(
                pickup_date=new_date,
                # Intern: het punt ligt vast en er is geen klant om te mailen.
                pickup_location_id=None if is_intern else d.get("pickup_location"),
                slot_present="pickup_time_start" in request.POST,
                pickup_time_start=d.get("pickup_time_start"),
                force_capacity_override=bool(d.get("force_capacity_override")),
                force_date_capacity=bool(d.get("force_date_capacity")),
                notify_customer=not is_intern and bool(d.get("notify_customer", True)),
            ),
            tenant=tenant,
            actor_user=request.user if request.user.is_authenticated else None,
        )
        if result.error is not None:
            messages.error(request, result.error)
            if result.capacity_date is not None:
                # De afhaalkaart toont dan "Toch verplaatsen" met deze poging.
                return redirect(
                    f"{reverse('orders:detail', kwargs={'order_id': order_id})}?"
                    + _toch_query(result.capacity_date, d, "pickup_time_start" in request.POST)
                )
            return redirect("orders:detail", order_id=order_id)

        _meld_wijziging(request, order, result, kind_label, is_intern=is_intern)
        return redirect("orders:detail", order_id=order_id)

    # product__parent: variant-regels vallen voor hun foto terug op het
    # hoofdproduct (variant heeft geen eigen foto). select_related voorkomt
    # een query per variant-regel.
    order_lines = order.lines.select_related("product", "product__parent").all()

    status_context = build_order_detail_status(
        order, update_status_url=reverse("orders:update_status", kwargs={"order_id": order.id})
    )

    logs_context = load_order_detail_logs(tenant=tenant, order=order)
    pickup_context = load_order_detail_pickup(tenant=tenant, order=order)
    split_context = load_order_detail_split(tenant=tenant, order=order)

    is_intern = order.is_intern
    context = {
        "order": order,
        # Interne bestelling voor een eigen verkooppunt (docs/features/eigen-verkooppunten.md).
        "is_intern": is_intern,
        "tenant": tenant,
        "kan_verwijderen": kan_bestelling_verwijderen(request, order),
        "slot_lookup": build_slot_lookup(tenant),
        "order_lines": order_lines,
        # Gefactureerd: regels liggen vast (OrderEditService.can_edit_lines). Het scherm
        # toont ze dan alleen-lezen, zodat een weigering van de server niet lijkt
        # alsof de wijziging is opgeslagen (KRS-2026-3007, 18 dec 2026).
        "regels_vast": order.invoice_id is not None,
        **status_context,
        **logs_context,
        "order_audit_logs": order_audit_logs(tenant, order),
        "today": date.today(),
        **pickup_context,
        "toch_poging": _toch_datum(request, order),
        **split_context,
        # Betaalwijze-keuze in de "Automatisch herhalen"-modal. De reden komt uit
        # dezelfde functie als de serializer en de service, zodat de bakker in de
        # uitgeschakelde optie precies leest waarom het niet kan.
        "recurring_payment_methods": BAKKER_KEUZES,
        "direct_debit_blocked_reason": (
            reden_in_taal(direct_debit_refusal_reason(tenant, order.customer))
            if order.customer_id
            else ""
        ),
        # Mag hier een vaste afspraak ontstaan? Leeg betekent ja; anders is dit
        # de reden die onder de knop komt in plaats van de knop.
        "recurring_blocked_reason": _recurring_blocked_reason(tenant, order),
        # Zendingblok bij post (docs/features/verzendkoppeling.md); None bij andere orders.
        "zending_blok": zending_blok(tenant, order),
        # Retouren per post (docs/features/retour.md); lege lijst bij andere orders.
        "retouren": _retour_kaarten(tenant, order),
        "retourcode_mogelijk": _retourcode_mogelijk(order),
        "herroepingen": herroeping_kaarten(tenant, order),
        **settlement_context(request, order),
        **betaalverzoek_context(order),
    }

    return render(request, "orders/order_detail.html", context)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def pickup_slot_options(request: HttpRequest, order_id: int) -> HttpResponse:
    """Fragment: het tijdsblok-<select> voor een (locatie, datum)-combinatie.

    Wordt door de orderdetail-edit-kaart opgehaald als de bakker datum of locatie
    wisselt (andere dag = andere blokken/bezetting). Tenant-isolatie: de order
    moet bij ``request.tenant`` horen (anders 404); een locatie van een andere
    tenant filtert weg tot een lege lijst (fail-closed, geen lek).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), id=order_id)

    form = PickupSlotOptionsForm(request.GET, tenant=tenant)
    options: list[dict[str, object]] = []
    if form.is_valid():
        loc_pk = form.cleaned_data.get("location_id")
        pdate = form.cleaned_data.get("date")
        if loc_pk and pdate:
            location = (
                PickupLocation.objects.filter(tenant=tenant, is_active=True)
                .filter(pk=loc_pk)
                .first()
            )
            if location is not None:
                options = build_slot_options(tenant, location, pdate, order.pickup_time_start)

    return render(
        request,
        "orders/detail/_pickup_slot_options.html",
        {"slot_options": options, "order": order},
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def update_order_status(request: HttpRequest, order_id: int) -> HttpResponse:
    """
    Update order status via OrderStatusService.

    Uses transition matrix to validate allowed status changes.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), id=order_id)

    if request.method != "POST":
        messages.error(request, "Invalid request method.")
        return redirect("orders:detail", order_id=order_id)

    status_form = OrderStatusUpdateForm(request.POST, tenant=tenant)
    if not status_form.is_valid():
        messages.error(request, _("Geen status opgegeven."))
        return redirect("orders:detail", order_id=order_id)

    d = status_form.cleaned_data
    new_status = d["new_status"]

    # Annuleren loopt expliciet via de annuleer-modal (orders/views/cancel.py),
    # zodat de bakker een keuze maakt over de refund. De statusdropdown mag
    # daarom nooit als parallel-route naar "cancelled" leiden.
    if new_status == "cancelled":
        messages.error(
            request,
            _("Annuleren gebeurt via de annuleer-knop, niet via de statusdropdown."),
        )
        return redirect("orders:detail", order_id=order_id)

    # Niet betaald en nog niets vastgelegd: eerst de afrekenkeuze. Bij een bestelling
    # die al afgerond is, kan die keuze achteraf.
    from orders.views.order_settlement import settlement_gate

    terug = settlement_gate(request, order, new_status)
    if terug is not None:
        return terug

    if new_status == order.status:
        messages.info(request, f'Order status is already "{new_status}".')
        return redirect("orders:detail", order_id=order_id)

    # Leg de oude status vast vóór de transitie: service.transition() muteert
    # order.status in-memory, dus daarna is is_status_revert niet meer te bepalen.
    old_status = order.status
    is_revert = is_status_revert(old_status, new_status)

    # Save cancellation reason if transitioning to cancelled
    cancellation_reason = ""
    if new_status == "cancelled":
        cancellation_reason = d.get("cancellation_reason", "")
        if cancellation_reason:
            order.cancellation_reason = cancellation_reason
            order.save(update_fields=["cancellation_reason"])

    # Bij een revert geven we de optionele revert_reason mee als audit-reden.
    reason = d.get("revert_reason", "") if is_revert else cancellation_reason

    # Save track & trace fields for shipping orders
    if new_status == "ready_shipping":
        track_trace_code = d.get("track_trace_code", "")
        track_trace_url = d.get("track_trace_url", "")
        update_fields: list[str] = []
        if track_trace_code:
            order.track_trace_code = track_trace_code
            update_fields.append("track_trace_code")
        if track_trace_url:
            order.track_trace_url = track_trace_url
            update_fields.append("track_trace_url")
        if update_fields:
            order.save(update_fields=update_fields)

    service = OrderStatusService()
    try:
        actor = request.user if request.user.is_authenticated else None
        service.transition(order, new_status, actor=actor, reason=reason, via="backoffice")
        logger.info(f"Order {order.id} status updated to '{new_status}'")
        if is_revert:
            messages.success(request, _("Order teruggezet naar In behandeling."))
        else:
            messages.success(
                request,
                _('Order status bijgewerkt naar "%(status)s".')
                % {"status": status_naam(new_status)},
            )

        # Demo: trigger email capture modal via query param.
        # Een revert stuurt geen mail, dus mag de capture-modal NOOIT triggeren;
        # sla de demo-redirect daarom over bij een revert.
        if request.tenant.is_demo and not is_revert:  # type: ignore[attr-defined]
            template_map = {
                "processing": "order_confirmation",
                "ready_pickup": "ready_for_pickup",
                "ready_shipping": "order_shipped",
                "cancelled": "order_cancelled",
            }
            demo_template = template_map.get(new_status)
            if demo_template:
                from django.urls import reverse

                url = reverse("orders:detail", kwargs={"order_id": order_id})
                return redirect(f"{url}?demo_email={demo_template}")
    except InvalidTransitionError as e:
        messages.error(request, _("Status wijziging niet toegestaan: %(fout)s") % {"fout": e})

    return redirect("orders:detail", order_id=order_id)


def _is_ajax(request: HttpRequest) -> bool:
    """Check if request is an AJAX request."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def bulk_update_status(request: HttpRequest) -> HttpResponse | JsonResponse:
    """
    Bulk update order status via OrderStatusService.

    This view:
    1. Transitions each order via OrderStatusService
    2. All updates are wrapped in a transaction for consistency
    3. Returns JSON for AJAX requests, redirect for normal requests
    """
    is_ajax = _is_ajax(request)

    if request.method != "POST":
        msg = "Invalid request method."
        if is_ajax:
            return JsonResponse({"success": False, "message": msg}, status=400)
        messages.error(request, msg)
        return redirect("orders:list")

    tenant = request.tenant  # type: ignore[attr-defined]
    bulk_form = BulkStatusUpdateForm(request.POST, tenant=tenant)
    if not bulk_form.is_valid():
        # Map form errors to the original messages
        errs = bulk_form.errors
        if "__all__" in errs:
            msg = str(errs["__all__"][0])
        elif "new_status" in errs:
            msg = _("Geen status opgegeven.")
        else:
            msg = _("Ongeldige invoer.")
        if is_ajax:
            return JsonResponse({"success": False, "message": msg}, status=400)
        messages.error(request, msg)
        return redirect("orders:list")

    d = bulk_form.cleaned_data
    new_status = d["new_status"]
    order_id_list: list[int] = d["order_ids"]

    # Fetch orders
    orders = list(Order.objects.for_tenant(tenant).filter(id__in=order_id_list))

    if not orders:
        msg = "No valid orders found."
        if is_ajax:
            return JsonResponse({"success": False, "message": msg}, status=400)
        messages.error(request, msg)
        return redirect("orders:list")

    # Transition each order via service
    service = OrderStatusService()
    updated_count = 0
    errors: list[str] = []

    actor = request.user if request.user.is_authenticated else None

    with transaction.atomic():
        for order in orders:
            try:
                service.transition(order, new_status, actor=actor, via="backoffice")
                updated_count += 1
            except InvalidTransitionError as e:
                errors.append(
                    _("Order %(nummer)s: %(fout)s")
                    % {"nummer": order.order_number or order.id, "fout": e}
                )

    logger.info(f"Bulk updated {updated_count} order(s) to status '{new_status}'")

    if errors:
        error_summary = "; ".join(errors[:3])
        if len(errors) > 3:
            error_summary += " " + _("(en %(aantal)s meer)") % {"aantal": len(errors) - 3}
        msg = _("%(aantal)s order(s) bijgewerkt. Fouten: %(fouten)s") % {
            "aantal": updated_count,
            "fouten": error_summary,
        }
    else:
        msg = _('%(aantal)s order(s) bijgewerkt naar status "%(status)s".') % {
            "aantal": updated_count,
            "status": status_naam(new_status),
        }

    # AJAX: return JSON response
    if is_ajax:
        return JsonResponse(
            {
                "success": updated_count > 0,
                "message": msg,
                "updated_count": updated_count,
                "error_count": len(errors),
            }
        )

    # Non-AJAX: use messages framework and redirect
    if errors:
        messages.warning(request, msg)
    else:
        messages.success(request, msg)
    return redirect("orders:list")


def _toch_query(dag: date, d: dict[str, Any], blok_meegestuurd: bool) -> str:
    """De geweigerde poging als query: datum, en locatie en blok als die meegingen."""
    params = {"toch_datum": dag.isoformat()}
    if d.get("pickup_location"):
        params["toch_locatie"] = str(d["pickup_location"])
    if blok_meegestuurd:
        blok = d.get("pickup_time_start")
        params["toch_blok"] = blok.strftime("%H:%M") if blok else ""
    if d.get("force_capacity_override"):
        # Het volle tijdsblok was in deze poging al bevestigd.
        params["toch_blok_vol"] = "1"
    return urlencode(params)


def _toch_datum(request: HttpRequest, order: Order) -> dict[str, Any] | None:
    """De poging waarmee de bakker na een capaciteitsweigering mag doorzetten.

    Komt uit de redirect na de weigering (``?toch_datum=``). Alleen een geldige,
    niet-verleden datum die afwijkt van de huidige; de POST toetst alles opnieuw
    (gesloten dag, dubbele levering, tijdsblok), alleen de product- en
    deegpotcapaciteit valt dan weg.
    """
    form = TochDatumForm(request.GET)
    if not form.is_valid():
        return None
    dag: date = form.cleaned_data["toch_datum"]
    if dag < date.today() or dag == order.fulfilment_date:
        return None
    blok = form.cleaned_data["toch_blok"]
    return {
        "datum": dag,
        "locatie": form.cleaned_data["toch_locatie"],
        "blok_meegestuurd": "toch_blok" in request.GET,
        "blok": blok.strftime("%H:%M") if blok else "",
        "blok_vol": form.cleaned_data["toch_blok_vol"],
    }
