"""Webshop self-service views: bestellingen, profiel, herinnering, unsubscribe."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.dates import WEEKDAYS
from django.utils.translation import pgettext
from django.views.decorators.http import require_POST

from accounts.forms import ShopProfileForm
from customers.services import upsert_customer_address
from pricing.utils import price_excl_to_incl


def _zet_herhaalpoort_op_de_kaarten(
    overview: Any, tenant: Any, customer: Any, account: Any
) -> dict[str, Any]:
    """Vul per kaart of hij automatisch kan terugkomen, en zo nee waarom niet.

    De poort wordt één keer per fulfilment-vorm bevraagd en niet per kaart: alle
    bestellingen in deze lijst zijn van dezelfde klant, dus het bezorgadres en
    het verzendkostenproduct zijn voor de hele lijst hetzelfde. Zo blijft het
    querybudget van de lijst staan en belooft geen enkele kaart iets wat de
    server daarna weigert.

    Returns de drie antwoorden, zodat de caller het afhaal-antwoord ook als
    paginabrede vlag kan doorgeven.
    """
    from recurring_orders.services.self_start import evaluate_recurring_start

    poort_per_vorm = {
        vorm: evaluate_recurring_start(tenant, customer, account, fulfilment_type=vorm)
        for vorm in ("pickup", "delivery", "counter")
    }
    for kaart in [*overview.active, *overview.past]:
        poort = poort_per_vorm.get(kaart.order.fulfilment_type or "pickup")
        if poort is None:
            continue
        kaart.recurring_allowed = poort.allowed
        kaart.recurring_reason = poort.reason
    return poort_per_vorm


def _dagenlijst(namen: list[str]) -> str:
    """Weekdagen als opsomming in de paginataal: "maandag, woensdag en vrijdag"."""
    if len(namen) < 2:
        return namen[0] if namen else ""
    return pgettext("opsomming", "%(reeks)s en %(laatste)s") % {
        "reeks": ", ".join(namen[:-1]),
        "laatste": namen[-1],
    }


@login_required(login_url="/account/login/")
def shop_orders(request: HttpRequest) -> HttpResponse:
    """Bestelgeschiedenis voor ingelogde klanten."""
    from decimal import Decimal

    from django.utils import timezone

    from accounts.utils import detect_reminder_pattern, get_customer_account
    from orders.models import Order, OrderLine
    from orders.services.account_orders_overview import build_for_customer
    from pricing.services import resolve_price_for_account
    from products.models import PriceCategory, Product
    from recipes.fun_facts import get_random_fun_fact
    from shop.views.agenda import komend
    from shop.views.recurring import vaste_bestelling_context

    account = get_customer_account(request)
    if not account:
        return redirect("/account/login/")

    tenant = getattr(request, "tenant", None)
    if account.tenant != tenant:
        return redirect("/account/login/")

    customer = account.customer
    # Nieuw/upsell tonen de prijs uit de groep van de klant, zoals de catalogus en de
    # checkout. Een product zonder prijs in die groep is voor deze klant niet te koop
    # en komt dus niet in de rij (1 dec 2026: een wholesale-klant zag kruidnoten met
    # alleen een retailprijs en liep vast bij afrekenen).
    klant_cat = (
        customer.price_category
        or PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    )

    def _klantprijs(p: Product) -> Decimal | None:
        """Weergaveprijs voor deze klant (incl/excl volgens de groep), of None."""
        if klant_cat is None:
            return None
        prijs = resolve_price_for_account(p, klant_cat, account)
        if prijs is None:
            return None
        vat_rate = p.vat_category.rate if p.vat_category else None
        if klant_cat.display_incl_vat and vat_rate is not None:
            return price_excl_to_incl(prijs, vat_rate)
        return prijs

    # Bulk price-lookup over alle unieke producten in deze klant zijn orders.
    # Vermijdt N+1 resolve_price-queries in de overview-service hieronder.
    order_ids = list(
        Order.objects.filter(customer=customer, tenant=tenant).values_list("id", flat=True)
    )
    unique_product_ids = set(
        OrderLine.objects.filter(order_id__in=order_ids)
        .values_list("product_id", flat=True)
        .distinct()
    )
    price_lookup: dict[int, Decimal] = {}
    # tenant-unscoped: ids uit tenant-gefilterde orders
    for product in Product.objects.filter(id__in=unique_product_ids).select_related("parent"):
        # "Huidige prijs" van de klant = met persoonlijke korting (account is hier
        # gegarandeerd niet-None). De retail-vergelijking verderop blijft ongekort.
        current_price = resolve_price_for_account(product, customer.price_category, account)
        if current_price is not None:
            price_lookup[product.id] = current_price

    # Read-side overview: splitsing actief/eerdere + per-order presentatiedata.
    today = timezone.localdate()
    overview = build_for_customer(customer, tenant, today, price_lookup)

    # Herinnerings-banner
    show_reminder_banner = False
    reminder_weekday: int | None = None
    if not account.reminder_shown and not account.reminder_days:
        pattern = detect_reminder_pattern(account)
        if pattern is not None:
            show_reminder_banner = True
            reminder_weekday = pattern

    # Weekdagen in de paginataal uit Django zelf; in NL woordelijk "maandag" t/m "zondag".
    dagnamen = [str(WEEKDAYS[d]) for d in range(7)]
    reminder_day_name = dagnamen[reminder_weekday] if reminder_weekday is not None else ""
    active_reminder_day_name = _dagenlijst([dagnamen[d] for d in account.reminder_days or []])

    # "Nieuw voor u" — producten die klant nog niet besteld heeft
    ordered_product_ids = set(
        OrderLine.objects.filter(order__customer=customer).values_list("product_id", flat=True)
    )
    new_products = (
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_shipping_fee=False, is_new_until__gte=today)
        .exclude(id__in=ordered_product_ids)
        .prefetch_related("prices__category")[:6]
    )
    new_products_with_prices = []
    for p in new_products:
        p.klantprijs = _klantprijs(p)
        if p.klantprijs:
            new_products_with_prices.append(p)

    # Upsell producten uit tenant-ingestelde categorie
    upsell_products: list[Product] = []
    upsell_category_name = ""
    if tenant and tenant.b2b_upsell_category_id:
        upsell_qs = (
            Product.objects.for_tenant(tenant)
            .filter(
                is_active=True,
                is_shipping_fee=False,
                categories=tenant.b2b_upsell_category,
            )
            .exclude(id__in=ordered_product_ids)
            .prefetch_related("prices__category")[:6]
        )
        upsell_category_name = tenant.b2b_upsell_category.name
        for p in upsell_qs:
            p.klantprijs = _klantprijs(p)
            if p.klantprijs:
                upsell_products.append(p)

    # Lege staat (alleen wanneer er helemaal geen orders zijn)
    has_orders = bool(overview.active or overview.past)
    fun_fact = get_random_fun_fact() if not has_orders else None

    poort_per_vorm = _zet_herhaalpoort_op_de_kaarten(overview, tenant, customer, account)
    from orders.services.recept_mail import zet_recepten_op_de_kaarten

    zet_recepten_op_de_kaarten([*overview.active, *overview.past], tenant)

    context: dict[str, Any] = {
        "overview": overview,
        "show_reminder_banner": show_reminder_banner,
        "reminder_weekday": reminder_weekday,
        "reminder_day_name": reminder_day_name,
        "active_reminder_day_name": active_reminder_day_name,
        "weekdagen_json": json.dumps(dagnamen),
        "has_active_reminder": bool(account.reminder_days),
        "new_products": new_products_with_prices,
        "upsell_products": upsell_products,
        "upsell_category_name": upsell_category_name,
        "fun_fact": fun_fact,
        "has_orders": has_orders,
        # Dezelfde bron als de wijzigpagina van een bestelling. Hing hier op het
        # rekening-vinkje, waardoor een klant die zichzelf net op incasso wilde
        # zetten de knop op de lijst niet zag en op de wijzigpagina wel.
        #
        # Twee antwoorden in plaats van één, want de kaarten in deze lijst kunnen
        # allebei de vormen hebben. Twee keer vragen in plaats van per kaart:
        # alle bestellingen zijn van dezelfde klant, dus het bezorgadres en het
        # verzendkostenproduct zijn voor de hele lijst hetzelfde. Zo blijft het
        # querybudget van de lijst staan.
        "can_start_recurring": poort_per_vorm["pickup"].allowed,
        # De agenda (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_21): Komend op datum, met de
        # geplande leveringen uit de vaste bestelling; daaronder het blok "Je vaste bestelling".
        "komend": komend(overview, account, tenant),
        **vaste_bestelling_context(account, tenant),
    }
    return render(request, "shop/account/bestellingen.html", context)


@login_required(login_url="/account/login/")
@require_POST
def shop_reminder_set(request: HttpRequest) -> HttpResponse:
    """Zet reminder_days op basis van gedetecteerd patroon."""
    from django.http import JsonResponse

    from accounts.utils import get_customer_account

    account = get_customer_account(request)
    if not account:
        return JsonResponse({"error": "Geen account gevonden."}, status=403)

    import json

    try:
        body = json.loads(request.body)
        weekday = int(body.get("weekday", -1))
    except (json.JSONDecodeError, ValueError, TypeError):
        return JsonResponse({"error": "Ongeldig verzoek."}, status=400)

    if weekday < 0 or weekday > 6:
        return JsonResponse({"error": "Ongeldige weekdag."}, status=400)

    account.reminder_days = [weekday]
    account.reminder_shown = True
    account.save(update_fields=["reminder_days", "reminder_shown"])
    return JsonResponse({"ok": True})


@login_required(login_url="/account/login/")
@require_POST
def shop_reminder_dismiss(request: HttpRequest) -> HttpResponse:
    """Weiger herinnering — banner verdwijnt permanent."""
    from django.http import JsonResponse

    from accounts.utils import get_customer_account

    account = get_customer_account(request)
    if not account:
        return JsonResponse({"error": "Geen account gevonden."}, status=403)

    account.reminder_shown = True
    account.save(update_fields=["reminder_shown"])
    return JsonResponse({"ok": True})


@login_required(login_url="/account/login/")
@require_POST
def shop_reminder_disable(request: HttpRequest) -> HttpResponse:
    """Zet herinnering uit vanuit bestellingen-pagina."""
    from django.http import JsonResponse

    from accounts.utils import get_customer_account

    account = get_customer_account(request)
    if not account:
        return JsonResponse({"error": "Geen account gevonden."}, status=403)

    account.reminder_days = []
    account.save(update_fields=["reminder_days"])
    return JsonResponse({"ok": True})


@login_required(login_url="/account/login/")
@require_POST
def shop_reminder_update(request: HttpRequest) -> HttpResponse:
    """Update reminder_days vanuit instellingen-sectie (multi-select weekdagen)."""
    from django.http import JsonResponse

    from accounts.utils import get_customer_account

    account = get_customer_account(request)
    if not account:
        return JsonResponse({"error": "Geen account gevonden."}, status=403)

    import json

    try:
        body = json.loads(request.body)
        days = body.get("days", [])
    except (json.JSONDecodeError, ValueError, TypeError):
        return JsonResponse({"error": "Ongeldig verzoek."}, status=400)

    if not isinstance(days, list):
        return JsonResponse({"error": "days moet een lijst zijn."}, status=400)

    # Valideer: elke waarde moet int 0-6 zijn
    valid_days: list[int] = []
    for d in days:
        try:
            day_int = int(d)
        except (ValueError, TypeError):
            return JsonResponse({"error": f"Ongeldige weekdag: {d}"}, status=400)
        if day_int < 0 or day_int > 6:
            return JsonResponse({"error": f"Weekdag moet 0-6 zijn: {day_int}"}, status=400)
        if day_int not in valid_days:
            valid_days.append(day_int)

    valid_days.sort()
    account.reminder_days = valid_days
    account.save(update_fields=["reminder_days"])
    return JsonResponse({"ok": True, "days": valid_days})


@login_required(login_url="/account/login/")
def shop_settings(request: HttpRequest) -> HttpResponse:
    """Instellingen-tab: bestelherinneringsdagen beheren."""
    import json

    from accounts.utils import get_customer_account

    account = get_customer_account(request)
    if not account:
        return redirect("/account/login/")

    tenant = getattr(request, "tenant", None)
    if account.tenant != tenant:
        return redirect("/account/login/")

    customer = account.customer
    context: dict[str, Any] = {
        "reminder_days_json": json.dumps(account.reminder_days),
        "has_active_reminder": bool(account.reminder_days),
        "customer_account": account,
        "email_prefs_json": json.dumps(
            {
                "reminder_days": account.reminder_days,
                "baking_reminder_enabled": customer.baking_reminder_enabled,
                "review_request_enabled": customer.review_request_enabled,
                "day_labels": [
                    pgettext("weekdag kort", "Ma"),
                    pgettext("weekdag kort", "Di"),
                    pgettext("weekdag kort", "Wo"),
                    pgettext("weekdag kort", "Do"),
                    pgettext("weekdag kort", "Vr"),
                    pgettext("weekdag kort", "Za"),
                    pgettext("weekdag kort", "Zo"),
                ],
            }
        ),
    }
    return render(request, "shop/account/instellingen.html", context)


@login_required(login_url="/account/login/")
def shop_profile(request: HttpRequest) -> HttpResponse:
    """Mijn gegevens: inzien en bewerken van klantgegevens."""
    from accounts.utils import get_customer_account
    from customers.models import Address

    account = get_customer_account(request)
    if not account:
        return redirect("/account/login/")

    tenant = getattr(request, "tenant", None)
    if account.tenant != tenant:
        return redirect("/account/login/")

    customer = account.customer
    is_business = customer.is_business
    saved = False

    if request.method == "POST":
        form = ShopProfileForm(request.POST, tenant=tenant)
        if form.is_valid():
            d = form.cleaned_data
            if d["name"]:
                customer.name = d["name"]
            customer.phone = d["phone"]

            if is_business:
                customer.company_name = d["company_name"]
                customer.vat_id = d["vat_id"]
                customer.kvk_number = d["kvk_number"]

            customer.save()

            upsert_customer_address(
                customer,
                "billing",
                {
                    "address_1": d["billing_address_1"],
                    "postcode": d["billing_postcode"],
                    "city": d["billing_city"],
                },
            )
            upsert_customer_address(
                customer,
                "shipping",
                {
                    "address_1": d["shipping_address_1"],
                    "postcode": d["shipping_postcode"],
                    "city": d["shipping_city"],
                },
            )
            saved = True

    billing = Address.objects.filter(customer=customer, kind="billing").first()
    shipping = Address.objects.filter(customer=customer, kind="shipping").first()

    context: dict[str, Any] = {
        "customer": customer,
        "billing": billing,
        "shipping": shipping,
        "is_business": is_business,
        "account": account,
        "saved": saved,
        "account_name": customer.name,
        "account_email": account.user.email or customer.email or "",
        "account_price_category": customer.price_category.name,
        "account_payment_term_days": account.payment_term_days,
        "account_allows_on_account": account.allows_on_account,
    }
    return render(request, "shop/account/gegevens.html", context)


# DEPRECATED: stille achterdeur voor afmeld-links in al verzonden mails (oud
# reminder_unsubscribe_token). Nieuwe mails gebruiken /account/mail/afmelden/ op
# het Customer-token. Opruimen via tracker-item f488 (~30 dagen na live).
def shop_unsubscribe(request: HttpRequest, token: str) -> HttpResponse:
    """Afmelden voor bestelherinnering via token in mail. Geen login vereist."""
    from uuid import uuid4

    from accounts.models import CustomerAccount

    try:
        account = CustomerAccount.objects.get(
            reminder_unsubscribe_token=token,
            tenant=request.tenant,  # type: ignore[attr-defined]
        )
    except CustomerAccount.DoesNotExist:
        return render(
            request,
            "shop/account/herinnering_uitgeschreven.html",
            {"success": False},
        )

    account.reminder_days = []
    account.reminder_unsubscribe_token = uuid4()
    account.save(update_fields=["reminder_days", "reminder_unsubscribe_token"])

    return render(
        request,
        "shop/account/herinnering_uitgeschreven.html",
        {"success": True},
    )
