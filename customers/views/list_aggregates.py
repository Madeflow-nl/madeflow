"""Query-helpers voor de klanten-lijst-API (twee-paden-aanpak, COMMIT_4).

De zware lijst-aggregaties (order_count, last_order_date, total_spent en de
`with_balance`-subqueries) schalen mee met het ORDERvolume. Bij de standaard-
sorteringen worden ze daarom alleen voor de getoonde pagina berekend (pad A):

- `customer_list_light_queryset` levert alleen de goedkope annotaties
  (Exists/Subquery + price_category_sort) voor filteren/sorteren/header-counts.
- `page_heavy_values` haalt de zware waarden in 1 query op voor een lijst
  klant-ids (de getoonde pagina) en levert ze als ``{pk: Customer}`` voor merge
  in Python.

Sorteren op een zware kolom (`HEAVY_SORT_KEYS`) heeft de waarde voor alle rijen
nodig en gebruikt daarom de volledige `_customer_base_queryset` (pad B, bewust
trager - zeldzame, expliciete gebruikersactie). Zie
docs/features/lijstpaginas-performance.md.
"""

from __future__ import annotations

from typing import Any

from django.db import models
from django.db.models import Count, Exists, Max, OuterRef, Q, Subquery, Sum

from accounts.models import CustomerAccount
from accounts.services.override_query import overrides_q

from ..models import Customer

# Sort-keys waarvan de sortering een zware annotatie over ALLE rijen nodig heeft.
# Deze nemen pad B (de volledige queryset). De rest sorteert op een model-veld of
# een goedkope annotatie en neemt pad A.
HEAVY_SORT_KEYS = frozenset({"order_count", "last_order_date", "total_spent", "outstanding_amount"})


def customer_list_light_queryset(tenant: Any) -> Any:
    """Lichte klant-queryset: alleen goedkope annotaties.

    Identiek aan `_customer_base_queryset` MINUS de orders-join-aggregaten en
    `with_balance`. Goed genoeg voor filteren, sorteren op lichte kolommen en de
    header-counts; de zware waarden komen via `page_heavy_values`.
    """
    return (
        Customer.objects.for_tenant(tenant)
        .filter(is_system=False)
        .select_related("price_category", "customeraccount")
        .annotate(
            price_category_sort=models.F("price_category__name"),
            has_account=Exists(
                CustomerAccount.objects.filter(customer=OuterRef("pk"), tenant=tenant)
            ),
            account_is_active=Subquery(
                CustomerAccount.objects.filter(customer=OuterRef("pk"), tenant=tenant).values(
                    "is_active"
                )[:1]
            ),
            has_override=Exists(
                CustomerAccount.objects.filter(customer=OuterRef("pk"), tenant=tenant).filter(
                    overrides_q()
                )
            ),
        )
    )


def page_heavy_values(tenant: Any, page_ids: list[int]) -> dict[int, Customer]:
    """Zware aggregaties voor ALLEEN de gegeven klant-ids (de getoonde pagina).

    Eén query met dezelfde Count/Max/Sum-annotaties + `with_balance` als de
    volledige route, gefilterd op ``pk__in=page_ids`` en tenant-gescoopt.
    Retourneert ``{pk: Customer}``; een id zonder rij (race: net verwijderd)
    ontbreekt simpelweg en valt bij serialisatie terug op nullen.
    """
    if not page_ids:
        return {}
    heavy = (
        Customer.objects.for_tenant(tenant)
        .filter(pk__in=page_ids)
        .annotate(
            order_count=Count("orders"),
            last_order_date=Max("orders__order_date"),
            total_spent=Sum("orders__total"),
        )
        .with_balance(tenant)
    )
    return {c.pk: c for c in heavy}


def apply_list_filters(
    qs: Any,
    *,
    tab: str,
    alleen_afwijkend: bool,
    price_category_id: int | None,
    search: str,
) -> Any:
    """Pas tab-, override-, categorie- en zoekfilter toe (identiek op licht én vol).

    Alle filters leunen op goedkope velden/annotaties (is_archived, has_account,
    customeraccount-join, has_override, price_category_id, naam/email/etc.), dus de
    set rijen is identiek op de lichte en de volledige queryset.
    """
    if tab == "gearchiveerd":
        qs = qs.filter(is_archived=True)
    elif tab == "met-login":
        qs = qs.filter(is_archived=False, has_account=True)
    elif tab == "op-rekening":
        qs = qs.filter(is_archived=False, customeraccount__allows_on_account=True)
    else:  # alle
        qs = qs.filter(is_archived=False)

    if alleen_afwijkend:
        qs = qs.filter(has_override=True)
    if price_category_id:
        qs = qs.filter(price_category_id=price_category_id)
    if search:
        qs = qs.filter(
            Q(name__icontains=search)
            | Q(email__icontains=search)
            | Q(phone__icontains=search)
            | Q(company_name__icontains=search)
            | Q(addresses__company__icontains=search)
        ).distinct()
    return qs
