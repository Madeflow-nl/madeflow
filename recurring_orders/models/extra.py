"""ScheduleExtraLine: één keer iets extra's bij de eerstvolgende run van een vaste bestelling.

Een extra regel hangt aan "de eerstvolgende run", niet aan een datum. Schuift de
afspraak door (Sla over, Pauzeer), dan gaat de extra mee naar de nieuwe eerstvolgende
afhaal. Zodra de generator de bestelling van die run maakt, wordt de regel verbruikt
(`consumed_at` en `consumed_order` gevuld) en gaat hij nooit nog eens mee.

Geen prijs op de regel: `Product` blijft source of truth via `pricing.services`.
Geen `selected_options` en geen `custom_text` in v1 (zie PLAN_EENMALIG_TOEVOEGEN).
"""

from __future__ import annotations

from typing import Any

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.managers import TenantQuerySet
from core.models.audit_log import ActorType

EXTRA_LINE_MIN_QUANTITY = 1
EXTRA_LINE_MAX_QUANTITY = 20


class ScheduleExtraLine(models.Model):
    """Eenmalige extra regel op een `OrderSchedule`, open tot de run hem verbruikt.

    Tenant-isolatie via `objects.for_tenant(tenant)`. Per schedule en product bestaat
    hoogstens één OPEN regel (partial unique op `consumed_at IS NULL`): nog een keer
    hetzelfde product kiezen telt op bij het aantal, het maakt geen tweede regel.
    Verbruikte regels blijven staan als historiek en blokkeren een nieuwe open regel niet.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    schedule = models.ForeignKey(
        "recurring_orders.OrderSchedule",
        on_delete=models.CASCADE,
        related_name="extra_lines",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="schedule_extra_lines",
    )
    quantity = models.PositiveSmallIntegerField(
        validators=[
            MinValueValidator(EXTRA_LINE_MIN_QUANTITY),
            MaxValueValidator(EXTRA_LINE_MAX_QUANTITY),
        ],
    )
    created_by_actor = models.CharField(max_length=16, choices=ActorType.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    consumed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Gevuld zodra de generator de regel in een bestelling heeft gezet.",
    )
    consumed_order = models.ForeignKey(
        "orders.Order",
        on_delete=models.SET_NULL,
        related_name="consumed_extra_lines",
        null=True,
        blank=True,
    )
    consumed_order_line = models.ForeignKey(
        "orders.OrderLine",
        on_delete=models.SET_NULL,
        related_name="consumed_extra_lines",
        null=True,
        blank=True,
        help_text=(
            "De orderregel waar deze extra in zit. Zo haalt het kruisje precies die "
            "regel weg en niet een vaste regel met hetzelfde product."
        ),
    )

    class Meta:
        app_label = "recurring_orders"
        db_table = "recurring_orders_scheduleextraline"
        ordering = ["id"]
        constraints = [
            # Partial unique: alleen OPEN regels zijn uniek per (schedule, product).
            # Twee keer hetzelfde product kiezen telt op; na verbruik mag een nieuwe
            # open regel voor hetzelfde product wel.
            models.UniqueConstraint(
                fields=["schedule", "product"],
                condition=models.Q(consumed_at__isnull=True),
                name="unique_open_extra_per_schedule_product",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "schedule", "consumed_at"],
                name="rec_extra_sched_open_idx",
            ),
        ]

    # Duck-type met `ScheduleTemplateLine` en `OrderLine`, zodat de prijsberekening
    # in `mandate_overview._line_amount` ook op een extra werkt. Een extra kent in
    # v1 geen opties en geen vrije tekst; dat is een bewuste keuze, geen data.
    selected_options: list[dict[str, Any]] = []
    custom_text: str | None = None

    def __str__(self) -> str:
        state = "open" if self.consumed_at is None else "verbruikt"
        return f"Extra {self.id}: {self.quantity}x product {self.product_id} ({state})"
