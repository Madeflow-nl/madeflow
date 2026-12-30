"""
Order query service - handles filtering and sorting of orders.

Separates business logic from views for better testability and reusability.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.db.models import Case, F, IntegerField, QuerySet, Value, When
from django.db.models.functions import Coalesce, TruncDate

from core.constants import (
    ORDER_LIST_DEFAULT_STATUSES,
    ORDER_SORT_KEYS,
    ORDER_STATUS_COMPLETED,
)
from core.models import Tenant
from orders.models import Order


@dataclass
class OrderFilters:
    """
    Filter parameters for order queries.

    Using a dataclass makes it type-safe and explicit what filters are available.
    """

    # Date filters
    pickup_date: date | None = None  # Single date (legacy support)
    start_date: date | None = None  # Date range start
    end_date: date | None = None  # Date range end

    # Entity filters
    # pickup_location_id/status: enkelvoud (legacy). pickup_location_ids/statuses:
    # meervoud (server-side multi-select uit het filterpaneel). Meervoud heeft
    # voorrang in de queryset-opbouw; enkelvoud is een lijst-van-1.
    pickup_location_id: int | None = None
    pickup_location_ids: list[int] = field(default_factory=list)
    customer_id: int | None = None
    status: str | None = None
    statuses: list[str] = field(default_factory=list)

    # Display options
    show_all_statuses: bool = False

    # Sorting
    sort_key: str | None = None
    sort_direction: str = "desc"


class OrderQueryService:
    """
    Service for building filtered and sorted order querysets.

    This moves business logic out of views, making it:
    - Easier to test (no HTTP requests needed)
    - Reusable (can be called from views, APIs, background jobs)
    - Maintainable (all query logic in one place)
    """

    def build_queryset(
        self, filters: OrderFilters, tenant: Tenant | None = None
    ) -> tuple[QuerySet[Order], dict[str, Any]]:
        """
        Build filtered and sorted order queryset.

        Args:
            filters: OrderFilters instance with all filter parameters
            tenant: When provided, scope results to this tenant.

        Returns:
            Tuple of (queryset, sort_info_dict)
            sort_info_dict contains: {"key": str, "dir": str}
        """
        # Start with base queryset (optimize with select_related)
        # tenant-unscoped: only-branch; caller geeft altijd tenant
        base = Order.objects.for_tenant(tenant) if tenant else Order.objects.all()
        qs: QuerySet[Order] = base.select_related("customer", "pickup_location")

        # Annotate effective_date so filtering and sorting treat pickup-orders
        # (pickup_date) and delivery-orders (delivery_date) uniformly. Without
        # this, delivery-orders (pickup_date IS NULL) cluster at one end of the
        # list and bypass the date-range filter.
        # Digital-orders (recepten per mail) hebben geen van beide: hun besteldag
        # telt, anders vallen ze als afgeronde datumloze order uit elk venster.
        qs = qs.annotate(
            effective_date=Coalesce(
                "pickup_date",
                "delivery_date",
                Case(When(fulfilment_type="digital", then=TruncDate("order_date"))),
            )
        )

        # Annotate a sort flag so afgeronde (completed) bestellingen altijd naar
        # onderen zakken, ongeacht welke kolom-sortering actief is. completed=1
        # sorteert na alle actieve statussen (=0). Zie _apply_sorting.
        qs = qs.annotate(
            is_completed_sort=Case(
                When(status=ORDER_STATUS_COMPLETED, then=Value(1)),
                default=Value(0),
                output_field=IntegerField(),
            )
        )

        # Apply filters (next step: implement each filter method)
        qs = self._apply_date_filters(qs, filters)
        qs = self._apply_entity_filters(qs, filters)
        qs = self._apply_status_filters(qs, filters)
        qs = self._apply_split_parent_filter(qs, filters)

        # Apply sorting
        qs, sort_info = self._apply_sorting(qs, filters)

        return qs, sort_info

    def _apply_date_filters(
        self, queryset: QuerySet[Order], filters: OrderFilters
    ) -> QuerySet[Order]:
        """Apply date-based filters on effective_date (pickup_date or delivery_date).

        Includes orders without any date set (they still need scheduling) EXCEPT
        when they are already completed: afgeronde orders zonder datum zijn
        historische Woo-imports (status=completed, pickup_date/delivery_date leeg)
        die anders het hele weekoverzicht zouden overspoelen. Die horen alleen
        mee als hun datum in het gevraagde venster valt.
        """
        from django.db.models import Q

        no_date = Q(effective_date__isnull=True) & ~Q(status=ORDER_STATUS_COMPLETED)

        # Filter by single day (legacy `pickup_date` filter param - kept for
        # backward compatibility, now matches effective_date so it works for
        # both pickup- and delivery-orders).
        if filters.pickup_date:
            return queryset.filter(Q(effective_date=filters.pickup_date) | no_date)

        # Filter by date range if start_date or end_date provided
        if filters.start_date or filters.end_date:
            if filters.start_date and filters.end_date:
                date_q = Q(
                    effective_date__gte=filters.start_date,
                    effective_date__lte=filters.end_date,
                )
            elif filters.start_date:
                date_q = Q(effective_date__gte=filters.start_date)
            else:
                date_q = Q(effective_date__lte=filters.end_date)
            queryset = queryset.filter(date_q | no_date)

        return queryset

    def _apply_entity_filters(
        self, queryset: QuerySet[Order], filters: OrderFilters
    ) -> QuerySet[Order]:
        """Apply location and customer filters."""
        # Filter by pickup_location. Meervoud (pickup_location_ids) heeft voorrang;
        # enkelvoud blijft als legacy-pad bestaan. Basis-qs is al for_tenant, dus
        # locaties van een andere tenant matchen sowieso niets (T5).
        if filters.pickup_location_ids:
            queryset = queryset.filter(pickup_location_id__in=filters.pickup_location_ids)
        elif filters.pickup_location_id:
            queryset = queryset.filter(pickup_location_id=filters.pickup_location_id)

        # Filter by customer
        if filters.customer_id:
            queryset = queryset.filter(customer_id=filters.customer_id)

        return queryset

    def _apply_status_filters(
        self, queryset: QuerySet[Order], filters: OrderFilters
    ) -> QuerySet[Order]:
        """Apply status filters."""
        # Filter op specifieke status(sen). Meervoud (statuses) heeft voorrang;
        # de enkelvoudige `status` blijft als legacy-pad bestaan. De allowlist-
        # validatie (geldige STATUS_CHOICES, onbekende genegeerd) gebeurt aan de
        # voordeur in helpers._build_order_queryset, niet hier.
        if filters.statuses:
            return queryset.filter(status__in=filters.statuses)
        if filters.status:
            return queryset.filter(status=filters.status)

        # Standaard toont de lijst de actieve statussen + afgeronde bestellingen
        # (grijs, onderaan). Andere terminal-statuses (cancelled/refunded/failed/
        # pending) blijven verborgen tenzij show_all_statuses.
        if not filters.show_all_statuses:
            queryset = queryset.filter(status__in=ORDER_LIST_DEFAULT_STATUSES)
            # Een tafel die nog loopt is geen bestelling om te bakken of af te
            # geven; die hoort in de kassa, niet in deze lijst. Met
            # show_all_statuses is hij wel te vinden.
            queryset = queryset.exclude(at_open_table=True)

        return queryset

    def _apply_split_parent_filter(
        self, queryset: QuerySet[Order], filters: OrderFilters
    ) -> QuerySet[Order]:
        """Always filter out split parent orders."""
        return queryset.exclude(is_split_parent=True)

    def _apply_sorting(
        self, queryset: QuerySet[Order], filters: OrderFilters
    ) -> tuple[QuerySet[Order], dict[str, Any]]:
        """Apply sorting to queryset."""
        sort_key = filters.sort_key
        sort_dir = filters.sort_direction

        # If no sort param provided, use default sort (original behavior).
        # Sort on effective_date so pickup- and delivery-orders interleave by
        # their actual relevant date instead of all delivery-orders clustering
        # at one end (pickup_date IS NULL).
        if not sort_key:
            # Binnen dezelfde dag chronologisch op afhaal-tijdslot (ochtend eerst);
            # orders zonder tijdslot achteraan (nulls_last).
            return queryset.order_by(
                "is_completed_sort",
                F("effective_date").desc(nulls_last=True),
                F("pickup_time_start").asc(nulls_last=True),
                "-order_date",
            ), {
                "key": "pickup_date",
                "dir": "desc",
            }

        # Validate sort_key against whitelist
        if sort_key not in ORDER_SORT_KEYS:
            sort_key = "pickup_date"
            sort_dir = "desc"

        # Validate sort_dir
        if sort_dir not in ["asc", "desc"]:
            sort_dir = "desc"

        # Get database field name. The "pickup_date" sort key is overridden to
        # the effective_date annotation so delivery-orders sort on delivery_date.
        db_field = "effective_date" if sort_key == "pickup_date" else ORDER_SORT_KEYS[sort_key]

        # Apply ordering with null-safe handling for nullable fields
        # (effective_date can be null when neither pickup nor delivery date is set;
        # pickup_location__name is null when there is no pickup_location).
        if sort_key == "pickup_date":
            if sort_dir == "desc":
                order_expr = F(db_field).desc(nulls_last=True)
            else:
                order_expr = F(db_field).asc(nulls_last=True)
            # Secundair op tijdslot binnen de dag (chronologisch, nulls_last).
            # is_completed_sort eerst: afgerond altijd onderaan, ook bij sorteren.
            queryset = queryset.order_by(
                "is_completed_sort",
                order_expr,
                F("pickup_time_start").asc(nulls_last=True),
                "-id",
            )
        elif sort_key == "pickup_location":
            # Null locations sort last regardless of direction
            if sort_dir == "desc":
                order_expr = F(db_field).desc(nulls_last=True)
            else:
                order_expr = F(db_field).asc(nulls_last=True)
            queryset = queryset.order_by("is_completed_sort", order_expr, "-id")
        else:
            # Standard ordering (prepend '-' for desc)
            order_field = f"-{db_field}" if sort_dir == "desc" else db_field
            queryset = queryset.order_by(
                "is_completed_sort", order_field, "-id"
            )  # Add id as secondary sort for consistency

        return queryset, {"key": sort_key, "dir": sort_dir}
