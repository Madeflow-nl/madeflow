"""ScheduleTemplate + ScheduleTemplateLine: dedicated template-domein voor recurring runs.

Vervangt op termijn de `OrderSchedule.template_order`-FK naar `orders.Order`. In deze
commit (COMMIT_4) staan de modellen los: er is nog geen FK vanuit `OrderSchedule`.
Data-migratie en dual-write komen in COMMIT_5 t/m 7.

Prijzen zijn NIET op de template-line opgeslagen: `Product` blijft source of truth
via `pricing.services.resolve_price()` op runtime. `selected_options` is een snapshot
in zelfde formaat als `orders.OrderLine.selected_options` (lijst van dicts met `id`,
`name`, `price`).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils.translation import gettext_lazy

from core.managers import TenantQuerySet

FULFILMENT_TYPE_CHOICES = [
    ("pickup", "Afhalen"),
    ("delivery", "Bezorgen"),
]

PAYMENT_METHOD_CHOICES = [
    ("mollie", gettext_lazy("Online betaling")),
    ("cod", gettext_lazy("Contant / pin")),
    ("on_account", gettext_lazy("Op rekening")),
    ("not_paid", gettext_lazy("Nog niet betaald")),
    # Automatische incasso (PLAN_HERHALING_INCASSO). Bewust alleen hier en niet in
    # Order.PAYMENT_METHOD_CHOICES: de generator vertaalt deze keuze naar een
    # `on_account`-order, het geld loopt via de maandfactuur.
    ("direct_debit", gettext_lazy("Automatische incasso")),
]


class ScheduleTemplate(models.Model):
    """Een blueprint voor recurring runs.

    Tenant-isolatie via `objects.for_tenant(tenant)`. Customer moet tot dezelfde
    tenant behoren (`clean()` valideert dat). Lege template (zonder lines) is op
    model-niveau toegestaan; service-laag dwingt "minstens 1 line bij gebruik" af.

    Een sjabloon kent twee vormen. Bij afhalen hoort een `pickup_location` en
    blijft het adres leeg; bij bezorgen is er geen afhaalpunt en draagt het
    sjabloon een adres-snapshot. De database bewaakt die scheiding, zodat een
    halve vorm niet stil kan ontstaan.

    Het adres is bewust een snapshot en geen FK naar `customers.Address`: een
    adres kan verdwijnen of wijzigen, en een lopende afspraak mag daar niet aan
    onderdoor gaan. Blijft de snapshot leeg, dan wint bij generatie het live
    adres van de klant, precies zoals `Order.get_effective_shipping_address()`.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    customer = models.ForeignKey("customers.Customer", on_delete=models.CASCADE)
    fulfilment_type = models.CharField(
        max_length=10,
        choices=FULFILMENT_TYPE_CHOICES,
        default="pickup",
        db_index=True,
        help_text="Vorm van de afspraak: pickup (afhalen) of delivery (bezorgen).",
    )
    pickup_location = models.ForeignKey(
        "orders.PickupLocation",
        on_delete=models.PROTECT,
        related_name="schedule_templates",
        null=True,
        blank=True,
        help_text="Alleen bij afhalen. Bij bezorgen leeg; zie de shipping_*-snapshot.",
    )
    payment_method = models.CharField(max_length=32, choices=PAYMENT_METHOD_CHOICES)
    notes = models.TextField(blank=True)

    # Adres-snapshot voor een bezorgafspraak, in dezelfde vorm en lengte als
    # `orders.Order.shipping_*`. Leeg bij een afhaalafspraak.
    shipping_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Volledige naam bezorgcontact",
    )
    shipping_company = models.CharField(
        max_length=255,
        blank=True,
        help_text="Bedrijfsnaam bezorging",
    )
    shipping_address_1 = models.CharField(
        max_length=255,
        blank=True,
        help_text="Bezorgadres regel 1",
    )
    shipping_address_2 = models.CharField(
        max_length=255,
        blank=True,
        help_text="Bezorgadres regel 2",
    )
    shipping_postcode = models.CharField(
        max_length=32,
        blank=True,
        help_text="Postcode bezorging",
    )
    shipping_city = models.CharField(
        max_length=255,
        blank=True,
        help_text="Plaats bezorging",
    )
    shipping_country = models.CharField(
        max_length=2,
        blank=True,
        help_text="Landcode bezorging (ISO 3166-1 alpha-2)",
    )

    # Migratie-spoor (COMMIT_5): wijst naar de OrderSchedule waaruit deze
    # ScheduleTemplate is afgeleid. Wordt gebruikt voor idempotente data-migratie.
    # Verdwijnt zodra de oude `template_order`-FK is uitgefaseerd (COMMIT_8+).
    # NB: geen db_index - botst met PostgreSQL deferred-trigger-mechaniek bij
    # AddField + RunPython in dezelfde atomic migratie. Field is tijdelijk en
    # lookups zijn schaars (alleen tijdens dual-write idempotency-check).
    legacy_schedule_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Tijdelijk spoor naar de OrderSchedule.id van waaruit deze "
        "template via data-migratie is aangemaakt. Mag in latere commits weg.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "recurring_orders"
        db_table = "recurring_orders_scheduletemplate"
        constraints = [
            # Afhalen zonder afhaalpunt bestaat niet, en bezorgen met een
            # afhaalpunt ook niet. Een sjabloon dat allebei half is genereert
            # elke week een order die nergens heen kan; dat mag de database
            # niet opslaan.
            models.CheckConstraint(
                condition=(
                    models.Q(fulfilment_type="pickup", pickup_location__isnull=False)
                    | models.Q(fulfilment_type="delivery", pickup_location__isnull=True)
                ),
                name="template_pickup_has_location_delivery_has_none",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "customer"], name="rec_tpl_tenant_cust_idx"),
        ]

    def __str__(self) -> str:
        return f"ScheduleTemplate {self.id} voor {self.customer}"

    def clean(self) -> None:
        """Customer moet tot dezelfde tenant behoren als de template."""
        super().clean()
        if self.customer_id and self.tenant_id and self.customer.tenant_id != self.tenant_id:
            raise ValidationError(
                {"customer": "Klant hoort niet bij dezelfde bakkerij als deze template."}
            )


class ScheduleTemplateLine(models.Model):
    """Regel binnen een ScheduleTemplate.

    Geen `unit_price`: prijs wordt bij ordercreatie opnieuw opgehaald via
    `pricing.services.resolve_price()`. `selected_options` houdt opties-snapshot
    voor consistentie met OrderLine; bij ordercreatie worden de IDs hergebruikt
    en server-side opnieuw geresolved (zie `_resolve_selected_options` in
    `orders.services.order_create`).
    """

    template = models.ForeignKey(
        ScheduleTemplate,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="schedule_template_lines",
    )
    quantity = models.PositiveIntegerField()
    selected_options = models.JSONField(
        default=list,
        blank=True,
        help_text='Snapshot: [{"id": "5", "name": "Glutenvrij", "price": "0.50"}]',
    )
    custom_text = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        help_text=(
            "Statische persoonlijke tekst voor deze schedule-regel "
            "(tekst-op-product feature). Elke gegenereerde order krijgt "
            "deze tekst; fee is live uit Product.custom_text_fee."
        ),
    )

    weekday = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(6)],
        help_text=(
            "Alleen voor deze weekdag (0 = maandag, 6 = zondag); leeg = alle dagen. Bij meerdere "
            "vaste dagen kan elke dag een eigen set regels hebben (`services.regels_voor`)."
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "recurring_orders"
        db_table = "recurring_orders_scheduletemplateline"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(weekday__isnull=True) | models.Q(weekday__lte=6),
                name="schedule_template_line_weekday_0_6",
            ),
        ]

    def __str__(self) -> str:
        return f"Line {self.id}: {self.quantity}x {self.product.name}"
