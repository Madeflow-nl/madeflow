"""ScheduleRunException: op één datum anders, of overgeslagen (PLAN_HERHAALBESTELLING_BEGRIJPELIJK fase B).

De klant wijzigt "alleen za 17 okt" van zijn vaste bestelling, ook als er voor die datum
nog geen bestelling bestaat. Geen bestaand mechanisme kan een latere levering raken
zonder de eerdere: Sla over schuift alleen `next_run_date` door en `ScheduleOrderLink`
vraagt een bestaande order. Deze tabel bewaart de uitzondering per (vaste bestelling,
datum); de generator past hem later toe (COMMIT_13). Nog geen lezer in deze commit.

`regels` is een snapshot in het formaat van `ScheduleTemplateLine`: product-id, aantal,
`selected_options` en `custom_text`. Geen prijs: die komt bij het genereren uit
`pricing.services`, zoals bij de vaste regels.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models

from core.constants import MAX_QUANTITY_PER_LINE
from core.managers import TenantQuerySet
from core.models.audit_log import ActorType

SOORT_OVERSLAAN = "overslaan"
SOORT_AFWIJKEND = "afwijkend"
SOORT_CHOICES = [
    (SOORT_OVERSLAAN, "Overgeslagen"),
    (SOORT_AFWIJKEND, "Alleen deze keer anders"),
]


class ScheduleRunException(models.Model):
    """Uitzondering op één leverdatum van een `OrderSchedule`.

    Contract: hoogstens één per (schedule, run_date). `overslaan` heeft geen regels;
    `afwijkend` heeft minstens één regel met een product van dezelfde tenant en een
    aantal van 1 tot `MAX_QUANTITY_PER_LINE` (`clean`). `save` weigert fail-closed een
    tenant die niet bij de vaste bestelling hoort. Tenant-isolatie via
    `objects.for_tenant(tenant)`.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    schedule = models.ForeignKey(
        "recurring_orders.OrderSchedule",
        on_delete=models.CASCADE,
        related_name="run_exceptions",
    )
    run_date = models.DateField(help_text="De leverdag (afhalen of bezorgen) die anders is.")
    soort = models.CharField(max_length=16, choices=SOORT_CHOICES)
    regels = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            'Alleen bij afwijkend: [{"product_id": 5, "quantity": 2, '
            '"selected_options": [], "custom_text": null}]'
        ),
    )
    created_by_actor = models.CharField(max_length=16, choices=ActorType.choices)
    toegepast_op_order = models.ForeignKey(
        "orders.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="run_exceptions",
        help_text="De bestelling die de generator met deze uitzondering maakte.",
    )
    samengevoegd_met = models.ForeignKey(
        "orders.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="samengevoegde_leveringen",
        help_text=(
            "Alleen bij overslaan: de losse bestelling waar de klant deze levering bij "
            "voegde (PLAN_LEVERING_ANDERE_DAG COMMIT_8)."
        ),
    )
    niet_ingepland = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            'Wat bij het genereren niet meer paste: [{"product_id": 5, "gevraagd": 4, '
            '"ingepland": 2}]. Leeg = alles ging mee.'
        ),
    )
    afgehandeld_op = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wanneer de generator deze dag passeerde zonder bestelling (overslaan, of "
            "afwijkend waarvan niets paste). Daarna is hij geen open keuze meer: de "
            "opruimstap meldt hem nooit als vervallen."
        ),
    )
    behoud = models.BooleanField(
        default=False,
        help_text=(
            "Vastgezet door 'deze en alle volgende' om een eerdere levering op de oude "
            "regels te houden; geen keuze van de klant. Telt niet als 'eenmalig anders' "
            "en wijkt voor een latere wijziging van de hele vaste bestelling."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "recurring_orders"
        db_table = "recurring_orders_schedulerunexception"
        ordering = ["run_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["schedule", "run_date"],
                name="unique_run_exception_per_schedule_date",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "run_date"], name="rec_runexc_tenant_date_idx"),
        ]

    def __str__(self) -> str:
        return (
            f"Uitzondering {self.id}: {self.soort} op {self.run_date} (schedule {self.schedule_id})"
        )

    def clean(self) -> None:
        """Soort en regels moeten bij elkaar passen; producten van dezelfde tenant."""
        super().clean()
        self._toets_tenant()
        if self.soort == SOORT_OVERSLAAN:
            if self.regels:
                raise ValidationError({"regels": "Een overgeslagen levering heeft geen regels."})
            return
        if self.soort != SOORT_AFWIJKEND:
            raise ValidationError({"soort": "Onbekende soort uitzondering."})
        self._toets_regels()

    def save(self, *args: Any, **kwargs: Any) -> None:
        self._toets_tenant()
        super().save(*args, **kwargs)

    def _toets_tenant(self) -> None:
        """Fail-closed: de uitzondering hoort bij dezelfde tenant als de vaste bestelling."""
        from recurring_orders.models.schedule import OrderSchedule

        hoort_erbij = OrderSchedule.objects.filter(
            pk=self.schedule_id, tenant=self.tenant_id
        ).exists()
        if self.tenant_id is None or not hoort_erbij:
            raise ValidationError("Deze vaste bestelling hoort niet bij deze bakkerij.")

    def _toets_regels(self) -> None:
        from products.models import Product

        if not isinstance(self.regels, list) or not self.regels:
            raise ValidationError({"regels": "Een afwijkende levering heeft minstens één regel."})
        product_ids: list[int] = []
        for regel in self.regels:
            if not isinstance(regel, dict):
                raise ValidationError({"regels": "Elke regel is een object."})
            product_id, quantity = regel.get("product_id"), regel.get("quantity")
            if not isinstance(product_id, int) or isinstance(product_id, bool):
                raise ValidationError({"regels": "Elke regel heeft een product."})
            if not isinstance(quantity, int) or not 1 <= quantity <= MAX_QUANTITY_PER_LINE:
                raise ValidationError(
                    {"regels": f"Het aantal moet tussen 1 en {MAX_QUANTITY_PER_LINE} liggen."}
                )
            if not isinstance(regel.get("selected_options", []), list):
                raise ValidationError({"regels": "Opties zijn een lijst."})
            tekst = regel.get("custom_text")
            if tekst is not None and (not isinstance(tekst, str) or len(tekst) > 500):
                raise ValidationError({"regels": "De tekst is te lang."})
            product_ids.append(product_id)
        bekend = set(
            Product.objects.for_tenant(self.tenant)
            .filter(pk__in=product_ids)
            .values_list("pk", flat=True)
        )
        if bekend != set(product_ids):
            raise ValidationError({"regels": "Een product hoort niet bij deze bakkerij."})
