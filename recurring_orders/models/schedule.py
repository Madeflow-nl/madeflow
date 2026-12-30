"""OrderSchedule (afspraak) en ScheduleOrderLink (run-historiek)."""

from __future__ import annotations

from datetime import date

from django.db import models
from django.utils.translation import gettext_lazy

from core.language_policy import SUPPORTED_LANGUAGES
from core.managers import TenantQuerySet

FREQUENCY_WEEKLY = "weekly"
FREQUENCY_BIWEEKLY = "biweekly"
FREQUENCY_MONTHLY = "monthly"
FREQUENCY_SPECIFIC_WEEKDAYS = "specific_weekdays"
FREQUENCY_CUSTOM_INTERVAL = "custom_interval"

FREQUENCY_CHOICES = [
    (FREQUENCY_WEEKLY, gettext_lazy("Wekelijks")),
    (FREQUENCY_BIWEEKLY, gettext_lazy("Tweewekelijks")),
    (FREQUENCY_MONTHLY, gettext_lazy("Maandelijks")),
    (FREQUENCY_SPECIFIC_WEEKDAYS, gettext_lazy("Specifieke weekdagen")),
    (FREQUENCY_CUSTOM_INTERVAL, gettext_lazy("Eigen interval")),
]


class OrderSchedule(models.Model):
    """Een vaste afspraak voor herhaalde bestellingen.

    Eigenaar van schedule-state: frequentie, klant, template-order, pauze, eigenaar
    (klant- of tenant-initiated). De cron-command (commit 3) leest deze schedules
    en maakt op `next_run_date` een nieuwe bestelling via `create_order()`.

    Tenant-isolatie via `objects.for_tenant(tenant)`.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    customer = models.ForeignKey("customers.Customer", on_delete=models.CASCADE)
    template_order = models.ForeignKey(
        "orders.Order",
        on_delete=models.PROTECT,
        related_name="recurring_schedules",
        null=True,
        blank=True,
        help_text=(
            "DEPRECATED sinds 2026-05-15 (COMMIT_8). Behouden voor audit-vangnet "
            "(6+ maanden) en backward-compat met UI-display + unique-constraint. "
            "Voor nieuwe code: lees uit `template` (ScheduleTemplate). "
            "Definitieve `DROP COLUMN` valt buiten PLAN_ORDER_WIJZIGING."
        ),
    )
    # COMMIT_6: dual-write FK naar de nieuwe ScheduleTemplate. Nullable tot
    # COMMIT_7 read-side overzet. Wordt door de backfill-migratie (COMMIT_5)
    # gevuld voor bestaande schedules en door `_maybe_dual_write_template`
    # voor nieuwe schedules wanneer de flag aan staat.
    template = models.ForeignKey(
        "recurring_orders.ScheduleTemplate",
        on_delete=models.PROTECT,
        related_name="schedules_via_new",
        null=True,
        blank=True,
    )

    frequency = models.CharField(max_length=32, choices=FREQUENCY_CHOICES)
    weekday_mask = models.JSONField(
        default=list,
        blank=True,
        help_text="Lijst van weekdagen 0-6 (ma=0). Alleen relevant bij specific_weekdays.",
    )
    interval_days = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Aantal dagen tussen runs. Alleen relevant bij custom_interval, range 1-365.",
    )

    start_date = models.DateField()
    next_run_date = models.DateField()
    last_generated_at = models.DateTimeField(null=True, blank=True)

    is_active = models.BooleanField(default=True)
    awaiting_confirmation = models.BooleanField(
        default=False,
        help_text=(
            "True = aangevraagd, wacht op de eerste iDEAL-betaling van de klant. "
            "De herhaling staat dan bewust inactief: er wordt niets gebakken en "
            "niets afgeschreven. False plus is_active=False betekent gestopt."
        ),
    )
    paused_until = models.DateField(
        null=True,
        blank=True,
        help_text="Pauzeer schedule tot deze datum. Niet generen zolang paused_until > today.",
    )

    # Taal van toekomstige leveringen van deze afspraak (COMMIT_55). Bestaande afspraken zijn
    # NL. Eigenaar is de afspraak zelf: niet de template_order (deprecated) en niet het
    # ScheduleTemplate, dat alleen producten en ritme draagt; een templatewissel raakt hem niet.
    language = models.CharField(
        max_length=2,
        choices=[(code, code) for code in SUPPORTED_LANGUAGES],
        default="nl",
        help_text="Taal van toekomstige bestellingen, mails en documenten: nl, en, de of fr.",
    )

    zonder_betaalweg_bedoeld = models.BooleanField(
        default=False,
        # Ook in de database: code zonder dit veld (terugdraaien naar een oudere versie)
        # kan dan nog vaste bestellingen aanmaken.
        db_default=False,
        help_text=(
            "True = bewust op rekening zonder betaalweg, omdat de bestelling de klant "
            "niets kostte (100% korting, zie self_start.nulpad_voor_bestelling). Valt "
            "een order later niet op nul uit, dan maakt de generator geen order op "
            "rekening maar meldt hij het de bakker. Gaat uit bij incasso of als de "
            "bakker het rekening-vinkje aanzet."
        ),
    )
    created_by_tenant = models.BooleanField(
        default=False,
        help_text="True = tenant heeft schedule aangemaakt (allows_on_account vereist niet). "
        "False = klant heeft schedule aangemaakt (vereist allows_on_account=True).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "recurring_orders"
        db_table = "recurring_orders_orderschedule"
        constraints = [
            # Partial unique: alleen ACTIEVE schedules zijn uniek per (tenant, customer, template_order).
            # Hierdoor kan een gestopte (is_active=False) schedule worden vervangen door een nieuwe.
            models.UniqueConstraint(
                fields=["tenant", "customer", "template_order"],
                condition=models.Q(is_active=True),
                name="unique_active_schedule_per_template_per_customer",
            ),
            # Lopen en wachten tegelijk bestaat niet. Twee booleans die samen een
            # toestand vormen ontsporen anders stil: er blijft een rij achter waar
            # geen enkel scherm nog van weet wat hij is.
            models.CheckConstraint(
                condition=~models.Q(is_active=True, awaiting_confirmation=True),
                name="schedule_not_active_while_awaiting_confirmation",
            ),
            models.CheckConstraint(
                condition=models.Q(language__in=SUPPORTED_LANGUAGES),
                name="schedule_language_supported",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "next_run_date", "is_active"],
                name="rec_sched_tenant_due_idx",
            ),
            models.Index(fields=["template"], name="rec_sched_template_idx"),
        ]

    @property
    def volgende_levering(self) -> date:
        """De volgende levering die doorgaat: `next_run_date`, maar nooit een overgeslagen dag.

        Gebruikt de cache van `services.overgeslagen.zet_overgeslagen` als een lijst-view
        die heeft gevuld; anders één query (COMMIT_18).
        """
        from recurring_orders.services.overgeslagen import volgende_niet_overgeslagen

        return volgende_niet_overgeslagen(self, self.next_run_date)

    def __str__(self) -> str:
        return f"Schedule {self.id} ({self.frequency}) voor {self.customer}"


class ScheduleOrderLink(models.Model):
    """Run-historiek: koppelt een schedule aan de bestelling die op een run-datum is gegenereerd.

    Per (schedule, run_date) precies een Order. Door OneToOneField op `order` werkt
    `order.schedule_link` als reverse-relation, gebruikt voor de "Herhaling"-badge in
    backoffice bestel-lijst (commit 6). Tenant-isolatie loopt via schedule.tenant.
    """

    schedule = models.ForeignKey(
        OrderSchedule,
        on_delete=models.CASCADE,
        related_name="links",
    )
    order = models.OneToOneField(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="schedule_link",
    )
    run_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "recurring_orders"
        db_table = "recurring_orders_scheduleorderlink"
        constraints = [
            models.UniqueConstraint(
                fields=["schedule", "run_date"],
                name="unique_link_per_schedule_per_run_date",
            ),
        ]

    def __str__(self) -> str:
        return f"Schedule {self.schedule_id} -> Order {self.order_id} ({self.run_date})"
