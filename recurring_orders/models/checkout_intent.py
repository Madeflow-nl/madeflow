"""Duurzame, nog niet uitvoerbare herhaalkeuze uit de webshop-checkout."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet
from recurring_orders.models.schedule import (
    FREQUENCY_CHOICES,
    FREQUENCY_CUSTOM_INTERVAL,
    FREQUENCY_SPECIFIC_WEEKDAYS,
)
from recurring_orders.models.template import PAYMENT_METHOD_CHOICES

INTENT_STATUS_PENDING = "pending"
INTENT_STATUS_ACTIVATED = "activated"
INTENT_STATUS_REJECTED = "rejected"
#: Betaald, herhaling klaargezet maar inactief; wacht op de klik in de mail. Alleen
#: bij ``requires_activation`` (vaste bestelling als gast).
INTENT_STATUS_AWAITING_ACTIVATION = "awaiting_activation"
#: Geen klik binnen de termijn, of activeren kon niet. Terminaal.
INTENT_STATUS_EXPIRED = "expired"
INTENT_STATUS_CHOICES = [
    (INTENT_STATUS_PENDING, "Wacht op betaling"),
    (INTENT_STATUS_ACTIVATED, "Geactiveerd"),
    (INTENT_STATUS_REJECTED, "Afgewezen"),
    (INTENT_STATUS_AWAITING_ACTIVATION, "Wacht op activatie"),
    (INTENT_STATUS_EXPIRED, "Vervallen"),
]


# Velden van het toestemmingsbewijs; onveranderlijk na aanmaken (COMMIT_61).
_BEWIJS = frozenset({"consent_snapshot", "consent_ip"})


class RecurringCheckoutIntent(models.Model):
    """Keuze tot settle haar omzet; de generator leest alleen ``OrderSchedule``."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    customer = models.ForeignKey("customers.Customer", on_delete=models.PROTECT)
    source_order = models.OneToOneField(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="recurring_checkout_intent",
    )
    frequency = models.CharField(max_length=32, choices=FREQUENCY_CHOICES)
    weekday_mask = models.JSONField(default=list, blank=True)
    interval_days = models.PositiveIntegerField(null=True, blank=True)
    start_date = models.DateField()
    payment_method = models.CharField(
        max_length=32,
        choices=PAYMENT_METHOD_CHOICES,
        blank=True,
        help_text="Leeg volgt de betaalwijze van de bronorder.",
    )
    status = models.CharField(max_length=24, choices=INTENT_STATUS_CHOICES, default="pending")
    activated_schedule = models.OneToOneField(
        "recurring_orders.OrderSchedule",
        on_delete=models.PROTECT,
        related_name="checkout_intent",
        null=True,
        blank=True,
    )
    activated_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    # Vaste bestelling als gast (docs/features/vaste-bestelling-als-gast.md). Bij
    # ``requires_activation`` ligt ``activated_schedule`` al vast zodra de intentie op
    # ``awaiting_activation`` staat: de klaargezette, nog inactieve herhaling.
    requires_activation = models.BooleanField(
        default=False,
        help_text="Waar: de herhaling start pas na de klik in de mail (mailbox-bewijs).",
    )
    activation_stamp = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Zit in de activatielink; een nieuwe stempel maakt oude links ongeldig.",
    )
    activation_mail_sent_at = models.DateTimeField(null=True, blank=True)
    activation_reminder_sent_at = models.DateTimeField(null=True, blank=True)
    activation_expires_at = models.DateTimeField(null=True, blank=True)
    # Bewijs van de aangevinkte incasso-toestemming (recurring_orders/services/consent.py);
    # gaat bij de eerste incassobetaling mee naar de machtiging.
    consent_snapshot = models.JSONField(default=dict, blank=True)
    consent_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "recurring_orders"
        db_table = "recurring_orders_checkoutintent"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        status=INTENT_STATUS_PENDING,
                        activated_schedule__isnull=True,
                        activated_at__isnull=True,
                        rejected_at__isnull=True,
                    )
                    | models.Q(
                        status=INTENT_STATUS_ACTIVATED,
                        activated_schedule__isnull=False,
                        activated_at__isnull=False,
                        rejected_at__isnull=True,
                    )
                    | models.Q(
                        status=INTENT_STATUS_REJECTED,
                        activated_schedule__isnull=True,
                        activated_at__isnull=True,
                        rejected_at__isnull=False,
                    )
                    | models.Q(
                        status=INTENT_STATUS_AWAITING_ACTIVATION,
                        requires_activation=True,
                        activated_schedule__isnull=False,
                        activated_at__isnull=True,
                        rejected_at__isnull=True,
                        activation_expires_at__isnull=False,
                    )
                    # Vervallen houdt de gestopte herhaling als spoor, maar kan ook
                    # zonder herhaling bestaan.
                    | models.Q(
                        status=INTENT_STATUS_EXPIRED,
                        requires_activation=True,
                        activated_at__isnull=True,
                        rejected_at__isnull=True,
                    )
                ),
                name="checkout_intent_state_consistent",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Het toestemmingsbewijs wordt bij aanmaken vastgelegd en verandert daarna nooit.

        COMMIT_61: intentie, machtiging en activatie delen dat ene bewijs; een latere
        taalwissel, bronwijziging of dubbele callback mag het niet herschrijven.
        """
        update_fields = kwargs.get("update_fields")
        raakt_bewijs = update_fields is None or bool(_BEWIJS & set(update_fields))
        if self.pk and raakt_bewijs:
            oud = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("consent_snapshot", "consent_ip")
                .first()
            )
            if oud is not None and (oud["consent_snapshot"], oud["consent_ip"]) != (
                self.consent_snapshot,
                self.consent_ip,
            ):
                raise ValueError("Het toestemmingsbewijs van een herhaalintentie verandert nooit.")
        super().save(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        # "Niet in het verleden" is single-field invoervalidatie en staat aan de
        # buitendeur (serializer) plus in save_checkout_intent (ADR-0002); hier niet,
        # want bij activatie is de datum geen invoer meer en mag hij verstreken zijn
        # (checkout_activation schuift dan door, BTR-2026-0010).
        errors = self._binding_errors()
        errors.update(self._rhythm_errors())
        if errors:
            raise ValidationError(errors)

    def _binding_errors(self) -> dict[str, str]:
        """Klopt de intentie met de bronorder waar hij aan hangt?

        Hier staan alleen de vragen die je aan de order zelf kunt stellen: hoort
        hij bij deze tenant en klant, is het geen toonbankverkoop, en ligt de
        startdatum na de fulfilment-datum. De twee bezorgvoorwaarden (een
        bruikbaar adres, en een verzendkostenproduct bij de bakkerij) hangen aan
        de bakkerij en de klantkaart in plaats van aan deze rij; die worden
        gesteld door `ensure_template_for_schedule` en door de poort in de views.
        """
        errors: dict[str, str] = {}
        if self.customer_id and self.tenant_id and self.customer.tenant_id != self.tenant_id:
            errors["customer"] = "Klant behoort tot een andere bakkerij."
        if self.source_order_id:
            order = self.source_order
            if self.tenant_id and order.tenant_id != self.tenant_id:
                errors["source_order"] = "Bronorder behoort tot een andere bakkerij."
            elif self.customer_id and order.customer_id != self.customer_id:
                errors["source_order"] = "Bronorder behoort tot een andere klant."
            elif order.fulfilment_type == "counter":
                errors["source_order"] = (
                    "Van een verkoop aan de toonbank kan geen vaste bestelling gemaakt worden."
                )
            elif order.fulfilment_type != "delivery" and order.pickup_location_id is None:
                errors["source_order"] = "Deze bestelling heeft geen afhaalpunt."
            elif order.fulfilment_date is None or self.start_date <= order.fulfilment_date:
                errors["start_date"] = (
                    "De vaste dag moet na de bezorgdatum van deze bestelling liggen."
                    if order.fulfilment_type == "delivery"
                    else "De vaste dag moet na de afhaaldatum van deze bestelling liggen."
                )
        if self.activated_schedule_id:
            schedule = self.activated_schedule
            assert schedule is not None
            if (
                schedule.tenant_id != self.tenant_id
                or schedule.customer_id != self.customer_id
                or schedule.template_order_id != self.source_order_id
            ):
                errors["activated_schedule"] = "Schedule hoort niet bij deze checkoutintentie."
        return errors

    def _rhythm_errors(self) -> dict[str, str]:
        mask = self.weekday_mask
        if not isinstance(mask, list) or any(
            not isinstance(day, int) or isinstance(day, bool) or day < 0 or day > 6 for day in mask
        ):
            return {"weekday_mask": "Weekdagen moeten unieke integers van 0 tot en met 6 zijn."}
        if len(set(mask)) != len(mask):
            return {"weekday_mask": "Weekdagen moeten uniek zijn."}
        if self.frequency == FREQUENCY_SPECIFIC_WEEKDAYS:
            if not mask or self.interval_days is not None:
                return {
                    "weekday_mask": "Vaste weekdagen vereisen alleen een niet-lege dagselectie."
                }
        elif self.frequency == FREQUENCY_CUSTOM_INTERVAL:
            if mask or self.interval_days is None or not 1 <= self.interval_days <= 365:
                return {"interval_days": "Eigen interval vereist 1 tot en met 365 dagen."}
        elif mask or self.interval_days is not None:
            return {"frequency": "Dit ritme gebruikt geen weekdagen of intervaldagen."}
        return {}
