"""Service-laag voor het customer-detail-profiel.

Eén entry-point `get_customer_detail_context()` levert de hele context-dict op
voor de klantpagina: identiteit + lifetime stats + account + addresses +
recurring schedules + paginated orders + top-10 invoices + filter-state.

Hot-path: zie PLAN_KLANTPROFIEL_OPRUIMEN.md Tripwire T1 voor het query-budget
en de redenering achter de 25-grens (assertNumQueries in tests_views.py).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, TypedDict

from django.core.paginator import Page, Paginator
from django.db.models import Case, Q, QuerySet, Sum, When
from django.db.models.functions import Coalesce, TruncDate
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext, gettext_noop

from accounts.services.facturatie_mode import (
    FacturatieMode,
    auto_send_blocker,
    build_facturatie_chip,
    derive_mode,
)
from accounts.services.overridable import OVERRIDABLE_FIELDS
from core.logging import get_logger
from customers.forms import CustomerTabFilterForm
from customers.models import Address, Customer
from customers.services.customer_timeline import SOORTEN as TIJDLIJN_SOORTEN
from notifications.services.email_type_labels import EMAIL_TYPE_LABELS
from notifications.services.mail_history import get_mail_history_for_customer
from orders.models import Invoice, Order, PickupLocation
from orders.utils import apply_date_range_filter
from payments.services_direct_debit import mandate_display
from pricing.services import get_effective_cutoff
from recurring_orders.models import OrderSchedule
from recurring_orders.services.bakker_overzicht import bakker_overzicht

logger = get_logger(__name__)

MAIL_HISTORY_PAGE_SIZE = 20

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from products.models import PriceCategory


PERIOD_CHOICES: tuple[tuple[str, str], ...] = (
    ("vandaag", gettext_noop("Vandaag")),
    ("week", gettext_noop("Deze week")),
    ("maand", gettext_noop("Deze maand")),
    ("alles", gettext_noop("Alles")),
    ("aangepast", gettext_noop("Aangepast")),
)
PERIOD_KEYS: frozenset[str] = frozenset(slug for slug, _ in PERIOD_CHOICES)

TAB_LABELS: tuple[tuple[str, str], ...] = (
    ("overzicht", gettext_noop("Overzicht")),
    ("instellingen", gettext_noop("Instellingen")),
    ("bestellingen", gettext_noop("Bestellingen")),
    ("facturen", gettext_noop("Facturen")),
    ("mail", gettext_noop("Mail")),
    ("tijdlijn", gettext_noop("Tijdlijn")),
)


class _LifetimeStats(TypedDict):
    total_orders: int
    total_value: Any  # Decimal | int (Sum kan 0 returnen)
    outstanding_amount: Any
    overdue_invoice_count: int


def get_customer_detail_context(
    customer_id: int, tenant: Tenant, request_get: Mapping[str, str]
) -> dict[str, Any]:
    """Bouw de complete context-dict voor templates/customers/customer_detail.html.

    Doet 1× `get_object_or_404` met select_related/prefetch voor de identiteits-laag,
    aparte querysets voor orders/invoices/schedules/locations. Tenant-isolation
    via `Customer.objects.for_tenant(tenant)` plus expliciete `tenant=tenant` op
    elke vervolgquery (defense-in-depth).
    """
    if tenant is None:
        raise TypeError("tenant is required (no implicit cross-tenant access)")

    customer = _get_customer_with_relations(customer_id, tenant)
    addresses = _split_addresses(customer)
    customer_account = getattr(customer, "customeraccount", None)

    today = date.today()
    selected_period, start_date, end_date = _resolve_period_filter(
        request_get, today=today, customer=customer
    )
    location_id = _parse_location_id(request_get)

    orders_qs = _build_orders_queryset(
        customer, tenant, selected_period, start_date, end_date, location_id
    )
    page_obj = _paginate(orders_qs, request_get.get("page"))
    _zet_overgeslagen_voor_orders(list(page_obj.object_list), tenant)
    aggregates = orders_qs.aggregate(total=Sum("total"))
    total_value = aggregates["total"] or 0

    recurring_schedules = _build_recurring_schedules(customer, tenant)
    invoices = _build_invoices_top10(customer, tenant)
    total_invoices_count = _count_total_invoices(customer, tenant)
    total_orders_count = _count_total_orders(customer, tenant)
    locations = _build_locations(customer, tenant)
    price_categories = _build_price_categories(tenant)
    lifetime_stats = _compute_lifetime_stats(customer, page_obj.paginator.count, total_value)
    override_rows = _build_override_rows(customer_account, customer.price_category)
    facturatie_rows = _build_facturatie_rows(customer_account)
    facturatie_signals = _build_facturatie_signals(customer_account, customer)
    facturatie_chip = _build_facturatie_chip(customer_account, customer)
    facturatie_modal = _build_facturatie_modal(customer_account, customer)
    # Effectieve cutoff-tijd (klantgroep -> tenant) voor het dynamische besteltijd-
    # voorbeeld in de override-modal. Leeg = geen tijd-grens ingesteld.
    effective_cutoff = get_effective_cutoff(tenant, customer.price_category)
    effective_cutoff_time = (
        effective_cutoff.cutoff_time.strftime("%H:%M") if effective_cutoff.cutoff_time else ""
    )
    mail_history, mail_history_total, mail_history_filters = _build_mail_history(
        customer, tenant, request_get
    )

    selected_tab = _resolve_tab(request_get)
    tab_choices = _build_tab_choices(total_orders_count, total_invoices_count, mail_history_total)

    return {
        "customer": customer,
        "customer_account": customer_account,
        "addresses": addresses,
        "page_obj": page_obj,
        "total_orders": page_obj.paginator.count,
        "total_value": total_value,
        "locations": locations,
        "recurring_schedules": recurring_schedules,
        # Machtiging-badge bij de herhalingen: één bron met het overzicht
        # (payments.services_direct_debit.mandate_display).
        "mandate_display": mandate_display(customer),
        "invoices": invoices,
        "lifetime_stats": lifetime_stats,
        "override_rows": override_rows,
        "facturatie_rows": facturatie_rows,
        "facturatie_signals": facturatie_signals,
        "facturatie_chip": facturatie_chip,
        "facturatie_modal": facturatie_modal,
        "mail_history": mail_history,
        "mail_history_total": mail_history_total,
        "mail_history_filters": mail_history_filters,
        "mail_type_choices": sorted(
            ((slug, gettext(label)) for slug, label in EMAIL_TYPE_LABELS.items()),
            key=lambda kv: kv[1],
        ),
        "tijdlijn_soorten": [(slug, gettext(label)) for slug, label in TIJDLIJN_SOORTEN.items()],
        "selected_period": selected_period,
        "period_choices": [(slug, gettext(label)) for slug, label in PERIOD_CHOICES],
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "filters": {
            "pickup_location": location_id,
        },
        "selected_tab": selected_tab,
        "tab_choices": tab_choices,
        "price_categories": price_categories,
        "effective_cutoff_time": effective_cutoff_time,
    }


def _build_mail_history(
    customer: Customer, tenant: Tenant, request_get: Mapping[str, str]
) -> tuple[list[Any], int, dict[str, Any]]:
    """Lees mail-historie querystring-params en haal events op via de service."""
    only_failed = (request_get.get("mail_only_failed") or "") == "1"
    type_filter = (request_get.get("mail_type") or "").strip() or None
    try:
        page = max(int(request_get.get("mail_page", "1")), 1)
    except (TypeError, ValueError):
        page = 1
    offset = (page - 1) * MAIL_HISTORY_PAGE_SIZE

    events, total = get_mail_history_for_customer(
        customer,
        tenant,
        only_failed=only_failed,
        type_filter=type_filter,
        limit=MAIL_HISTORY_PAGE_SIZE,
        offset=offset,
    )
    filters = {
        "only_failed": only_failed,
        "type": type_filter,
        "page": page,
        "page_size": MAIL_HISTORY_PAGE_SIZE,
        "has_prev": page > 1,
        "has_next": (offset + MAIL_HISTORY_PAGE_SIZE) < total,
    }
    return events, total, filters


def _plain(value: object) -> str:
    """Standaardweergave van een override-waarde.

    Alleen echt leeg (None of "") wordt een leeg vak. Nul blijft zichtbaar ("0",
    "0.00"): een uitzondering "0 dagen vooraf" of "geen minimum" moet de bakker zien.
    Ja/nee wordt "Ja"/"Nee" in plaats van "True"/"False".
    """
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return gettext("Ja") if value else gettext("Nee")
    return str(value)


def _build_override_rows(
    customer_account: CustomerAccount | None, price_category: PriceCategory | None
) -> list[dict[str, Any]]:
    """Bouw één rij per override-veld in OVERRIDABLE_FIELDS (is_override=True)."""
    rows: list[dict[str, Any]] = []
    for field_name, spec in OVERRIDABLE_FIELDS.items():
        if not spec.is_override:
            continue
        if customer_account is not None:
            raw = getattr(customer_account, f"{field_name}_override", None)
        else:
            raw = None
        is_override = raw not in ("", None)
        category_default = (
            getattr(price_category, spec.category_default_attr, None)
            if price_category is not None
            else None
        )
        show = spec.display or _plain
        rows.append(
            {
                "field_name": field_name,
                "label": gettext(spec.label),
                "current_value": raw if is_override else None,
                "current_label": show(raw) if is_override else "",
                "category_default": category_default,
                "category_label": show(category_default),
                "is_override": is_override,
                "modal_help": gettext(spec.modal_help) if spec.modal_help else "",
            }
        )
    return rows


def _build_facturatie_rows(
    customer_account: CustomerAccount | None,
) -> list[dict[str, Any]]:
    """Bouw één rij per facturatie-veld (is_override=False).

    Lege rij-set als de klant nog geen webshop-account heeft.
    """
    if customer_account is None:
        return []

    rows: list[dict[str, Any]] = []
    for field_name, spec in OVERRIDABLE_FIELDS.items():
        if spec.is_override:
            continue
        if field_name == "next_invoice_date":
            # Geen generieke tabelrij: de datum heeft een eigen regel + Aanpassen-
            # affordance in _facturatie.html (geen dubbele weergave).
            continue
        value = getattr(customer_account, field_name, None)
        rows.append(
            {
                "field_name": field_name,
                "label": gettext(spec.label),
                "current_value": value,
                "modal_help": gettext(spec.modal_help) if spec.modal_help else "",
            }
        )
    return rows


def _build_facturatie_signals(
    customer_account: CustomerAccount | None,
    customer: Customer,
) -> dict[str, bool]:
    """Read-only facturatie-signalen voor de klantkaart (geen logica in template).

    - ``not_scheduled``: periodieke frequentie maar (nog) geen ``next_invoice_date``
      -> de klant loopt mee maar is nog niet ingepland (slaapt).
    - ``autosend_without_email``: auto-versturen staat aan terwijl er geen
      e-mailadres op de klant staat -> de factuur kan niet automatisch verstuurd
      worden. ``customer.email`` is de klantkaart-proxy voor de verzend-bron.
    """
    if customer_account is None:
        return {"not_scheduled": False, "autosend_without_email": False}

    not_scheduled = (
        customer_account.invoice_frequency != "manual" and not customer_account.next_invoice_date
    )
    has_email = bool((customer.email or "").strip())
    autosend_without_email = bool(customer_account.auto_send_invoice) and not has_email
    return {
        "not_scheduled": not_scheduled,
        "autosend_without_email": autosend_without_email,
    }


def _build_facturatie_chip(
    customer_account: CustomerAccount | None,
    customer: Customer,
) -> dict[str, str] | None:
    """Chip-samenvatting van de facturatie-stand voor de klantkaart (geen query).

    Leidt de stand af uit de bestaande velden en bouwt de chip; ``customer.tenant``
    is al geladen via ``select_related("tenant")`` (geen extra query). None als de
    klant nog geen webshop-account heeft.
    """
    if customer_account is None:
        return None
    mode = derive_mode(customer_account.invoice_frequency, customer_account.auto_send_invoice)
    return build_facturatie_chip(
        mode=mode,
        frequency=customer_account.invoice_frequency,
        next_invoice_date=customer_account.next_invoice_date,
        tenant_auto_send_on=customer.tenant.auto_send_invoices,
    )


def _build_facturatie_modal(
    customer_account: CustomerAccount | None,
    customer: Customer,
) -> dict[str, Any] | None:
    """Begin-staat voor de 3-standen-modal (geen query; alles al geladen).

    Levert de voorgeselecteerde stand, een zinnige frequentie + datum, en de
    op-rekening/e-mail-blocker voor de greyout van stand 'Automatisch'. Een
    geblokkeerde 'auto' valt voor de modal-selectie terug op 'concept' (de chip
    toont los daarvan de echte stand). None als de klant geen account heeft.
    """
    if customer_account is None:
        return None
    has_email = bool((customer.email or "").strip())
    blocker = auto_send_blocker(customer_account.allows_on_account, has_email)
    mode = derive_mode(customer_account.invoice_frequency, customer_account.auto_send_invoice)
    if mode == FacturatieMode.AUTO and blocker is not None:
        mode = FacturatieMode.CONCEPT
    frequency = customer_account.invoice_frequency
    if frequency == "manual":
        # Zinnige default zodra de bakker Concept/Automatisch kiest.
        frequency = "weekly"
    next_date = customer_account.next_invoice_date
    return {
        "mode": str(mode),
        "frequency": frequency,
        "next_invoice_date": next_date.isoformat() if next_date else "",
        "auto_blocker": blocker,
        "tenant_auto_send_on": customer.tenant.auto_send_invoices,
    }


def _resolve_period_filter(
    query: Mapping[str, str], *, today: date, customer: Customer
) -> tuple[str, date, date]:
    """Bepaal (selected_period, start_date, end_date) uit de querystring.

    Whitelist op `period`; onbekende waarde valt stil terug op "alles". Bij
    "aangepast" of bij losse start_date/end_date zonder period: parse de datums,
    bij parse-error stille fallback naar "alles". start_date en end_date zijn
    altijd ingevuld zodat de Export-link altijd geldige datums meekrijgt.
    """
    period_raw = (query.get("period") or "").strip().lower()
    start_str = query.get("start_date")
    end_str = query.get("end_date")

    if period_raw in PERIOD_KEYS:
        period = period_raw
    elif start_str or end_str:
        period = "aangepast"
    else:
        period = "alles"

    if period == "vandaag":
        return period, today, today
    if period == "week":
        return period, today - timedelta(days=today.weekday()), today
    if period == "maand":
        return period, today.replace(day=1), today
    if period == "aangepast":
        try:
            start = date.fromisoformat(start_str) if start_str else today
            end = date.fromisoformat(end_str) if end_str else today
        except ValueError:
            # Beslispunt-log: ongeldige aangepaste datum -> stil terug naar "alles".
            logger.info("customer_period_filter_fallback", customer_id=customer.id)
            return "alles", customer.created_at.date(), today
        return period, start, end
    return "alles", customer.created_at.date(), today


def _parse_location_id(query: Mapping[str, str]) -> int | None:
    raw = query.get("pickup_location")
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _get_customer_with_relations(customer_id: int, tenant: Tenant) -> Customer:
    """Eén query: customer + price_category + tenant + customeraccount + with_balance annotaties.

    Addresses gaat via prefetch_related (aparte 2e query, geen N+1).
    """
    qs = (
        Customer.objects.for_tenant(tenant)
        .select_related("price_category", "tenant", "customeraccount")
        .prefetch_related("addresses")
        .with_balance(tenant)
    )
    return get_object_or_404(qs, id=customer_id)  # type: ignore[no-any-return]


def _split_addresses(customer: Customer) -> dict[str, Address | None]:
    addr_list = list(customer.addresses.all())
    return {
        "billing": next((a for a in addr_list if a.kind == Address.KIND_BILLING), None),
        "shipping": next((a for a in addr_list if a.kind == Address.KIND_SHIPPING), None),
    }


def _build_orders_queryset(
    customer: Customer,
    tenant: Tenant,
    selected_period: str,
    start_date: date,
    end_date: date,
    location_id: int | None,
) -> QuerySet[Order]:
    qs: Any = Order.objects.filter(customer=customer, tenant=tenant).select_related(
        "pickup_location", "schedule_link__schedule"
    )

    # Digital-orders (recepten per mail) hebben geen afhaaldatum: hun besteldag
    # telt, anders staan ze alleen onder periode "alles".
    qs = qs.annotate(
        tab_datum=Coalesce(
            "pickup_date", Case(When(fulfilment_type="digital", then=TruncDate("order_date")))
        )
    )
    if selected_period != "alles":
        qs = apply_date_range_filter(
            qs, start_date.isoformat(), end_date.isoformat(), field_name="tab_datum"
        )

    if location_id is not None:
        qs = qs.filter(pickup_location_id=location_id)

    return qs.order_by("-tab_datum", "-order_date")  # type: ignore[no-any-return]


def _zet_overgeslagen_voor_orders(orders: list[Order], tenant: Tenant) -> None:
    """De tooltip "volgende ..." per herhaalorder zonder query per rij (COMMIT_18)."""
    from recurring_orders.services.overgeslagen import zet_overgeslagen

    schedules = [
        o.schedule_link.schedule
        for o in orders
        if getattr(o, "schedule_link", None) is not None and o.schedule_link.schedule is not None
    ]
    zet_overgeslagen(schedules, tenant)


def _paginate(orders_qs: QuerySet[Order], page_number: str | None) -> Page[Order]:
    paginator = Paginator(orders_qs, 20)
    return paginator.get_page(page_number)


def _build_recurring_schedules(customer: Customer, tenant: Tenant) -> list[OrderSchedule]:
    """De vaste bestellingen van deze klant: wat loopt, plus wat nog wacht.

    Bewust niet active-only: een aanvraag die op bevestiging wacht was hier
    onzichtbaar, terwijl de bakker juist bij de klant kijkt als hij zich afvraagt
    waarom er nog niets loopt. Gestopt blijft weg; dat is verleden tijd.

    Elke herhaling krijgt `bakker` (`bakker_overzicht`): de vaste inhoud en de
    klaarstaande bestellingen, dezelfde bron als het paneel in /herhalingen/.
    Een klant heeft er meestal één of twee, dus een ronde queries per herhaling.
    """
    schedules = list(
        OrderSchedule.objects.for_tenant(tenant)
        .filter(customer=customer)
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        # Wat bakker_overzicht per herhaling leest (tenant, prijscategorie, afhaalpunt) in één ronde.
        .select_related(
            "tenant",
            "customer__price_category",
            "template__pickup_location",
            "template_order",
        )
        # Uitzonderingen voor het bakkersoverzicht in één query voor alle herhalingen.
        .prefetch_related("run_exceptions")
        .order_by("next_run_date")
    )
    from recurring_orders.services.overgeslagen import zet_overgeslagen

    zet_overgeslagen(schedules, tenant)
    for schedule in schedules:
        schedule.bakker = bakker_overzicht(schedule)
    return schedules


def _build_invoices_top10(customer: Customer, tenant: Tenant) -> QuerySet[Invoice]:
    return (
        Invoice.objects.filter(orders__customer=customer, tenant=tenant)
        .distinct()
        .order_by("-invoice_date")[:10]
    )


def _build_locations(customer: Customer, tenant: Tenant) -> QuerySet[PickupLocation]:
    return (  # type: ignore[no-any-return]
        PickupLocation.objects.for_tenant(tenant)
        .filter(orders__customer=customer)
        .distinct()
        .order_by("name")
    )


def _resolve_tab(query: Mapping[str, str]) -> str:
    """Bepaal actieve tab via CustomerTabFilterForm-whitelist (fail-closed naar 'overzicht')."""
    form = CustomerTabFilterForm(query)
    form.is_valid()  # whitelist + fallback gebeurt in clean_tab, geen errors mogelijk
    return str(form.cleaned_data.get("tab", "overzicht"))


def _build_tab_choices(
    total_orders_count: int, total_invoices_count: int, mail_history_total: int
) -> list[tuple[str, str, int | None]]:
    """Bouw (slug, label, count_or_None) tuples voor de tab-bar.

    Overzicht en Instellingen krijgen geen count (geen logische telling).
    """
    counts: dict[str, int | None] = {
        "overzicht": None,
        "instellingen": None,
        "bestellingen": total_orders_count,
        "facturen": total_invoices_count,
        "mail": mail_history_total,
        "tijdlijn": None,  # laadt los bij de eerste klik, dus geen telling
    }
    return [(slug, gettext(label), counts[slug]) for slug, label in TAB_LABELS]


def _build_price_categories(tenant: Tenant) -> QuerySet[Any]:
    """Actieve prijscategorieen voor klantgroep-select in inline-edit-form."""
    from products.models import PriceCategory

    return (  # type: ignore[no-any-return]
        PriceCategory.objects.for_tenant(tenant).filter(is_active=True).order_by("name")
    )


def _count_total_orders(customer: Customer, tenant: Tenant) -> int:
    """Totaal aantal orders voor deze klant (ongefilterd, voor tab-count)."""
    return Order.objects.filter(customer=customer, tenant=tenant).count()


def _count_total_invoices(customer: Customer, tenant: Tenant) -> int:
    """Totaal aantal facturen voor deze klant (ongefilterd, voor tab-count)."""
    return Invoice.objects.filter(orders__customer=customer, tenant=tenant).distinct().count()


def _compute_lifetime_stats(
    customer: Customer, total_orders: int, total_value: Any
) -> _LifetimeStats:
    """Lifetime stats: gebruikt `outstanding_amount`/`overdue_invoice_count` annotaties
    die al op de customer-instance zitten via `with_balance(tenant)` in de fetch.
    Geen extra query."""
    return {
        "total_orders": total_orders,
        "total_value": total_value,
        "outstanding_amount": getattr(customer, "outstanding_amount", 0),
        "overdue_invoice_count": getattr(customer, "overdue_invoice_count", 0),
    }
