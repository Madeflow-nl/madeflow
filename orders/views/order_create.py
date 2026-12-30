"""Orders views: order creation (POS/counter)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods

from accounts.utils import account_for_customer
from core.constants import BACKOFFICE_ORDER_PAYMENT_METHODS
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from customers.models import Customer
from customers.services import create_customer, get_or_create_counter_customer
from orders.forms import NewCustomerForm, OrderCreateForm
from orders.forms_order_create import INTERN
from orders.models import Order, OrderCreatedVia, PickupLocation
from orders.services._order_confirmation_email import enqueue_order_payment_request
from orders.services.capacity_error import CapacityError, bakker_tekst
from orders.services.interne_bestelling import InterneBestelling, maak_interne_bestelling
from orders.services.order_create import OrderLineInput, create_order_with_capacity_override
from orders.services.order_creation_flow import settle_zero_amount_order
from orders.services.order_payment_link import create_order_payment_link
from orders.services.order_payment_link_opnieuw import linkgegevens
from orders.services.shipping_address import (
    MissingShippingAddressError,
    build_shipping_address_for_customer,
)

logger = get_logger(__name__)

# Backoffice-specifieke labels voor de betaalwijze-dropdown (overschrijven het
# generieke PAYMENT_METHOD_CHOICES-label). mollie = betaalverzoek mailen.
_BACKOFFICE_PAYMENT_LABELS = {"mollie": gettext_lazy("Betaalverzoek sturen (klant betaalt online)")}


def _optional_int(value: Any) -> int | None:
    """JSON-waarde -> int of None (lege/0/None -> None)."""
    return int(value) if value else None


def _free_line_input(line: dict[str, Any], display_incl_vat: bool) -> OrderLineInput:
    """Vrije regel (los bedrag) uit een JSON-line: volgt de order (incl/excl),
    GEEN plafond (bakker wordt vertrouwd, anders dan de kassa).

    ``product_id`` wordt meegegeven als de line die (foutief) ook draagt, zodat
    de service-XOR (``_validate_lines``) hem fail-closed weigert via de bestaande
    ``except ValueError`` in de view -- geen extra branch in ``_handle_post``.
    Een onleesbaar bedrag valt terug op 0 (service weigert <= 0 met nette melding).
    """
    try:
        free_amount = Decimal(str(line.get("free_amount")))
    except (InvalidOperation, TypeError, ValueError):
        free_amount = Decimal("0")
    return OrderLineInput(
        product_id=_optional_int(line.get("product_id")),
        free_amount=free_amount,
        quantity=int(line.get("quantity", 1) or 1),
        incl_vat=display_incl_vat,
        preset_id=_optional_int(line.get("preset_id")),
        vat_category_id=_optional_int(line.get("vat_category_id")),
        description=str(line.get("description", "")),
    )


def _parse_lines(lines_json: str, display_incl_vat: bool = False) -> list[OrderLineInput]:
    """
    Parse order lines JSON into list of OrderLineInput.

    Een productregel heeft ``product_id`` + ``quantity``; een vrije regel (los
    bedrag) heeft ``free_amount`` + een tarief-bron (``preset_id`` of
    ``vat_category_id``) en volgt de order (``display_incl_vat``). De gedeelde
    service is het fail-closed vangnet (tarief, tenant, bedrag > 0, XOR).
    Returns empty list if JSON is empty or invalid.
    """
    if not lines_json:
        return []

    try:
        lines = json.loads(lines_json)
    except json.JSONDecodeError:
        return []

    result = []
    for line in lines:
        if line.get("free_amount") is not None:
            result.append(_free_line_input(line, display_incl_vat))
            continue

        product_id = line.get("product_id")
        quantity = line.get("quantity", 0)

        if product_id and quantity > 0:
            custom_text = line.get("custom_text")
            result.append(
                OrderLineInput(
                    product_id=int(product_id),
                    quantity=int(quantity),
                    selected_option_ids=line.get("selected_option_ids", []),
                    custom_text=str(custom_text) if custom_text else None,
                )
            )

    return result


def _get_or_create_customer(
    request: HttpRequest,
    order_data: dict[str, Any],
) -> Customer | None:
    """
    Resolve customer from validated form data.

    Returns existing or newly created Customer, or None if validation fails.
    Adds error messages to request on failure.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    customer_type = order_data["customer_type"]

    if customer_type == "new":
        customer_form = NewCustomerForm(request.POST, tenant=tenant)
        if not customer_form.is_valid():
            for errors in customer_form.errors.values():
                messages.error(request, str(errors[0]))
            return None
        cd = customer_form.cleaned_data
        return create_customer(
            tenant=tenant,
            name=cd["new_customer_name"],
            email=cd["new_customer_email"],
            phone=cd.get("new_customer_phone", ""),
            actor=request.user,
            request=request,
        )
    else:
        customer_id = order_data.get("existing_customer")
        if not customer_id:
            messages.error(request, _("Selecteer een klant."))
            return None

        try:
            customer: Customer = Customer.objects.for_tenant(tenant).get(pk=customer_id)
            return customer
        except Customer.DoesNotExist:
            messages.error(request, _("Klant niet gevonden."))
            return None


def _build_context(tenant: Any) -> dict[str, Any]:
    """Build template context for order creation (Alpine fetches products via API)."""
    from orders.models import FreeLinePreset
    from products.models import PriceCategory, VatCategory

    today = date.today().isoformat()
    qs = PickupLocation.objects.for_tenant(tenant)
    # Kiesbaar = actief en de beschikbaarheidsperiode is nog niet voorbij.
    pickup_locations = qs.bookable_on(timezone.localdate()).order_by("name")

    pickup_locations_data = [{"id": loc.pk, "name": loc.name} for loc in pickup_locations]
    # Eigen verkooppunten (markt, tweede winkel): zonder actief punt geen derde Klant-knop.
    eigen_verkooppunten = qs.filter(is_active=True, is_eigen_verkooppunt=True).order_by("name")
    eigen_verkooppunten_data = [{"id": p.pk, "name": p.name} for p in eigen_verkooppunten]
    # Backoffice-orderdropdown: op-rekening / nog-niet-betaald, plus een
    # betaalverzoek (mollie) MAAR alleen als de tenant een eigen Mollie-key heeft
    # (het verzoek gaat naar de Mollie-rekening van de bakker). De mollie-optie
    # krijgt een sprekend backoffice-label i.p.v. het generieke "Online betaling".
    has_mollie = bool(getattr(tenant, "mollie_api_key", "") or "")
    payment_methods_data = [
        {"value": v, "label": str(_BACKOFFICE_PAYMENT_LABELS.get(v, label))}
        for v, label in Order.PAYMENT_METHOD_CHOICES
        if v in BACKOFFICE_ORDER_PAYMENT_METHODS and (v != "mollie" or has_mollie)
    ]
    # Vrije regel (COMMIT_9): actieve presets + tenant-BTW-categorieen voeden de
    # tarief-keuze; de incl/excl-map laat het bedrag-label meebewegen met de
    # prijscategorie van de gekozen klant. Read-feed (write-kant = COMMIT_8);
    # GEEN plafond (backoffice is onbegrensd). Tenant-gescoopt via for_tenant.
    free_line_presets_data = [
        {"id": p.pk, "name": p.name, "rate": str(p.vat_category.rate)}
        for p in FreeLinePreset.objects.for_tenant(tenant).active().select_related("vat_category")
    ]
    vat_categories_data = [
        {"id": v.pk, "name": v.name, "rate": str(v.rate)}
        for v in VatCategory.objects.for_tenant(tenant).order_by("rate")
    ]
    price_category_incl_data = {
        pc.slug: pc.display_incl_vat for pc in PriceCategory.objects.for_tenant(tenant)
    }

    return {
        "today": today,
        "pickup_locations_data": pickup_locations_data,
        "eigen_verkooppunten_data": eigen_verkooppunten_data,
        "payment_methods_data": payment_methods_data,
        "free_line_presets_data": free_line_presets_data,
        "vat_categories_data": vat_categories_data,
        "price_category_incl_data": price_category_incl_data,
    }


def _capacity_problem_context(e: ValueError) -> dict[str, Any]:
    """Problems voor de "Bekijk limieten"-knop; leeg bij een kale ValueError.

    Losse helper zodat het foutpad in ``_handle_post`` geen extra branch krijgt
    (radon-grens: de functie staat al op grade D).
    """
    if isinstance(e, CapacityError):
        return {"capacity_problems": e.problems}
    return {}


def _build_error_context(
    request: HttpRequest, tenant: Any, order_form: OrderCreateForm
) -> dict[str, Any]:
    """Context na een afgewezen POST, met de ingevoerde state om te herstellen.

    De herstel-snapshot komt uit het ``pos_restore_state``-veld van de gebonden
    form (een client-side JSON-blob met winkelwagen, klant en scalars). Hij wordt
    via json_script teruggegeven en is puur voor re-display; ``create_order()``
    gebruikt hem nooit. Bij een ongeldige/lege blob: geen herstel (fail-safe).
    """
    context = _build_context(tenant)
    raw = order_form["pos_restore_state"].value() or ""
    restore: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            restore = parsed
    context["restore_state"] = restore
    return context


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET", "POST"])
def order_create(request: HttpRequest) -> HttpResponse:
    """Manual order creation view (toonbank/telefoon orders)."""
    if request.method == "POST":
        return _handle_post(request)

    tenant = request.tenant  # type: ignore[attr-defined]
    context = _build_context(tenant)
    return render(request, "orders/order_create.html", context)


def _invalid_form_response(
    request: HttpRequest, tenant: Any, order_form: OrderCreateForm
) -> HttpResponse:
    """Toon de voordeur-fouten als melding en het formulier opnieuw.

    De formvelden zijn verborgen Alpine-inputs; daarom komen de fouten (bv.
    betaalverzoek zonder Mollie-key/e-mail, geen eigen verkooppunt gekozen)
    expliciet als melding in beeld.
    """
    for err in (
        *order_form.non_field_errors(),
        *order_form.errors.get("order_lines_json", []),
        *order_form.errors.get("eigen_verkooppunt", []),
        *order_form.errors.get("pickup_date", []),
    ):
        messages.error(request, str(err))
    context = _build_error_context(request, tenant, order_form)
    return render(request, "orders/order_create.html", context)


def _handle_post(request: HttpRequest) -> HttpResponse:
    """Handle POST request for order creation."""
    tenant = request.tenant  # type: ignore[attr-defined]

    order_form = OrderCreateForm(request.POST, tenant=tenant)
    if not order_form.is_valid():
        return _invalid_form_response(request, tenant, order_form)

    d = order_form.cleaned_data
    if d["customer_type"] == INTERN:
        return _handle_intern(request, order_form)
    fulfilment_type = d["fulfilment_type"]

    # 1. Parse and validate customer
    customer_type = d["customer_type"]
    has_customer_data = customer_type == "new" or d.get("existing_customer") is not None

    if has_customer_data:
        customer = _get_or_create_customer(request, d)
        if not customer:
            context = _build_error_context(request, tenant, order_form)
            return render(request, "orders/order_create.html", context)
    elif fulfilment_type == "counter":
        # Counter orders: fall back to system customer
        customer = get_or_create_counter_customer(tenant)
    else:
        # Pickup/delivery: customer required
        messages.error(request, _("Selecteer een klant."))
        context = _build_error_context(request, tenant, order_form)
        return render(request, "orders/order_create.html", context)

    # 2. Parse and validate order lines (vrije regel volgt de order incl/excl)
    display_incl_vat = customer.price_category.display_incl_vat
    lines = _parse_lines(d["order_lines_json"], display_incl_vat=display_incl_vat)
    if not lines:
        messages.error(request, _("Voeg minimaal een product toe."))
        context = _build_error_context(request, tenant, order_form)
        return render(request, "orders/order_create.html", context)

    # 3. Fulfilment-related fields
    payment_method = d["payment_method"]
    notes = d.get("notes", "")

    pickup_date: date | None = None
    delivery_date: date | None = None
    pickup_location: PickupLocation | None = None
    shipping_address: dict[str, Any] | None = None

    if fulfilment_type == "pickup":
        # Pickup: date and location required
        if not d.get("pickup_date"):
            messages.error(request, _("Selecteer een afhaaldatum."))
            context = _build_error_context(request, tenant, order_form)
            return render(request, "orders/order_create.html", context)
        pickup_date = d["pickup_date"]

        if not d.get("pickup_location"):
            messages.error(request, _("Selecteer een afhaallocatie."))
            context = _build_error_context(request, tenant, order_form)
            return render(request, "orders/order_create.html", context)
        try:
            pickup_location = PickupLocation.objects.for_tenant(tenant).get(pk=d["pickup_location"])
        except PickupLocation.DoesNotExist:
            messages.error(request, _("Afhaallocatie niet gevonden."))
            context = _build_error_context(request, tenant, order_form)
            return render(request, "orders/order_create.html", context)

    elif fulfilment_type == "delivery":
        if not d.get("delivery_date"):
            messages.error(request, _("Selecteer een geldige bezorgdatum."))
            context = _build_error_context(request, tenant, order_form)
            return render(request, "orders/order_create.html", context)
        delivery_date = d["delivery_date"]

        try:
            shipping_address = build_shipping_address_for_customer(customer)
        except MissingShippingAddressError:
            messages.error(
                request,
                _("Geen bezorgadres gevonden voor deze klant. Voeg eerst een shipping adres toe."),
            )
            context = _build_error_context(request, tenant, order_form)
            return render(request, "orders/order_create.html", context)

    elif fulfilment_type == "counter":
        # Counter: no date needed (auto today), location optional
        pickup_date = None  # Service uses today for counter
        loc_id = d.get("pickup_location")
        if loc_id:
            try:
                pickup_location = PickupLocation.objects.for_tenant(tenant).get(pk=loc_id)
            except PickupLocation.DoesNotExist:
                pass  # Optional for counter

    # 4. Create order via service. Bij een cap-botsing beslist de balie: zonder
    #    de bewuste override-vlag (de tweede POST na de "Toch doorzetten"-modal)
    #    propageert de CapacityError gewoon naar het foutpad hieronder.
    #    Een administratieve invoer (bestelling die al geleverd is) zet de
    #    klant-bevestiging stil; de vlag komt alleen van deze backoffice-form.
    suppress_confirmation = d.get("suppress_confirmation_email", False)
    try:
        order, _token = create_order_with_capacity_override(
            allow_override=d.get("allow_capacity_override", False),
            staff_user=request.user,
            request=request,
            customer=customer,
            lines=lines,
            fulfilment_type=fulfilment_type,
            payment_method=payment_method,
            price_category_slug=customer.effective_price_category_slug,
            pickup_date=pickup_date,
            delivery_date=delivery_date,
            pickup_location=pickup_location,
            shipping_address=shipping_address,
            notes=notes,
            tenant=tenant,
            account=account_for_customer(customer),
            wants_invoice=d.get("wants_invoice", False),
            created_via=OrderCreatedVia.STAFF_BACKOFFICE,
            notify_customer=not suppress_confirmation,
        )
    except ValueError as e:
        logger.warning(f"ValueError in order_create: {e}")
        messages.error(
            request,
            _("Fout bij aanmaken bestelling: %(fout)s") % {"fout": bakker_tekst(e)},
        )
        context = _build_error_context(request, tenant, order_form)
        context.update(_capacity_problem_context(e))
        return render(request, "orders/order_create.html", context)
    except ValidationError as e:
        logger.warning(f"ValidationError in order_create: {e}")
        messages.error(request, _("Fout bij aanmaken bestelling: %(fout)s") % {"fout": e.message})
        context = _build_error_context(request, tenant, order_form)
        return render(request, "orders/order_create.html", context)
    except Exception as e:
        logger.error(f"Unexpected error in order_create: {e}", exc_info=True)
        messages.error(request, _("Er ging iets mis. Probeer opnieuw."))
        context = _build_error_context(request, tenant, order_form)
        return render(request, "orders/order_create.html", context)

    # 5. Bevestigingsmail wordt verzonden door de centrale side-effect-flow
    #    in create_order() -> finalize_order_status(). Skip-regels (counter,
    #    recurring, staff-backoffice voor bakker-mail) zitten in
    #    orders/services/order_creation_flow.py.

    # 6. Betaalverzoek (mollie): eigen afhandeling (betaallink + mail), geen
    #    Mollie-redirect. De order blijft pending tot de klant betaalt.
    if payment_method == "mollie":
        return _handle_mollie_order(request, order, customer.email)

    # 7. Success: redirect back to kassa for next order
    return _created_response(request, order, suppressed=suppress_confirmation)


def _handle_intern(request: HttpRequest, order_form: OrderCreateForm) -> HttpResponse:
    """Bestelling van de bakker zelf voor een eigen verkooppunt (markt, tweede winkel).

    Alleen punt, dag en regels tellen; klant, betaalwijze, factuurwens en prijs
    bepaalt de service (systeemklant van het punt, cod, prijs 0, geen omzet, geen
    mail). Een limiet blokkeert niet; wat erboven uitkomt meldt het scherm.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    d = order_form.cleaned_data
    lines = _parse_lines(d["order_lines_json"])
    if not lines:
        messages.error(request, _("Voeg minimaal een product toe."))
        return render(
            request, "orders/order_create.html", _build_error_context(request, tenant, order_form)
        )
    try:
        resultaat = maak_interne_bestelling(
            tenant, d["eigen_verkooppunt"], d["pickup_date"], lines, request.user
        )
    except (ValueError, ValidationError) as e:
        logger.warning(f"Interne bestelling geweigerd: {e}")
        fout = e.message if isinstance(e, ValidationError) else bakker_tekst(e)
        messages.error(request, _("Fout bij aanmaken bestelling: %(fout)s") % {"fout": fout})
        return render(
            request, "orders/order_create.html", _build_error_context(request, tenant, order_form)
        )
    _meld_intern(request, resultaat, d["pickup_date"])
    return redirect("orders:detail", order_id=resultaat.order.pk)


def _meld_intern(request: HttpRequest, resultaat: InterneBestelling, dag: date) -> None:
    """Meld de interne bestelling, plus wat boven het deeg of een limiet uitkwam."""
    messages.success(
        request,
        _("Aangemaakt. Staat in de productie van %(dag)s.") % {"dag": date_format(dag, "l j F")},
    )
    buiten_deeg = sum(resultaat.buiten_deeg.values())
    if buiten_deeg:
        messages.warning(
            request,
            _("%(aantal)s meer dan er in het deeg past; bak die er zelf bij.")
            % {"aantal": buiten_deeg},
        )
    boven_limiet = sum(resultaat.boven_limiet.values())
    if boven_limiet:
        messages.warning(
            request,
            _("%(aantal)s boven de limiet; mag wel, de webshop verkoopt dan niets meer.")
            % {"aantal": boven_limiet},
        )


def _created_response(request: HttpRequest, order: Order, *, suppressed: bool) -> HttpResponse:
    """Meld de aangemaakte bestelling en ga terug naar het invoerscherm.

    Is de klant-bevestiging bewust stilgezet (administratieve invoer), dan zegt
    de melding dat er niets is gemaild en legt een audit-regel vast wie dat
    besloot; anders blijft de bestaande melding staan.
    """
    if suppressed:
        log_activity(
            tenant=order.tenant,
            actor=request.user,
            action="order_bevestiging_onderdrukt",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            request=request,
        )
        messages.success(
            request,
            _("Bestelling #%(nummer)s aangemaakt. De klant kreeg geen bevestiging.")
            % {"nummer": order.order_number},
        )
    else:
        messages.success(
            request, _("Bestelling #%(nummer)s aangemaakt!") % {"nummer": order.order_number}
        )
    return redirect("orders:create")


def _handle_mollie_order(request: HttpRequest, order: Order, customer_email: str) -> HttpResponse:
    """Handel een staff-order met betaalwijze mollie af: EUR 0-settle of betaalverzoek.

    Een EUR 0-order (bijv. een gratis order) krijgt geen betaalverzoek: de
    betaallink zou ``None`` geven en de order in pending-limbo laten. Die settelen
    we direct naar processing (de klant-bevestiging loopt mee via de transitie-
    side-effects, net als bij een cod-staff-order). Alle andere bedragen lopen via
    het gewone betaalverzoek (betaallink plus mail).
    """
    if order.total is not None and order.total <= 0:
        settle_zero_amount_order(order)
        messages.success(
            request,
            _("Bestelling #%(nummer)s aangemaakt (gratis, geen betaling nodig).")
            % {"nummer": order.order_number},
        )
        return redirect("orders:create")
    return _handle_betaalverzoek(request, order, customer_email)


def _handle_betaalverzoek(request: HttpRequest, order: Order, customer_email: str) -> HttpResponse:
    """Genereer de betaallink en verstuur de betaalverzoek-mail voor ``order``.

    GEEN Mollie-redirect (de bakker betaalt niet zelf); de order blijft pending
    tot de klant betaalt (webhook COMMIT_2). Faalt de link (fail-closed service),
    dan blijft de order staan met een waarschuwing i.p.v. een halve staat.
    """
    if not create_order_payment_link(order):
        messages.warning(
            request,
            _(
                "Bestelling aangemaakt, maar de betaallink kon niet worden gemaakt. "
                "Probeer het betaalverzoek opnieuw vanaf de bestelling."
            ),
        )
        return redirect("orders:detail", order_id=order.pk)

    enqueue_order_payment_request(order)
    log_activity(
        tenant=order.tenant,
        actor=request.user,
        action="betaalverzoek_verstuurd",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        # Linkbedrag: order-detail waarschuwt als het totaal er later van afwijkt.
        changes=linkgegevens(order),
        request=request,
    )
    messages.success(
        request, _("Betaalverzoek verstuurd naar %(email)s.") % {"email": customer_email}
    )
    return redirect("orders:detail", order_id=order.pk)
