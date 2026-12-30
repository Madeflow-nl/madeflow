"""Herroeping bij een post-bestelling: de vastlegging van de wettelijke herroeping.

Zie ``docs/features/herroeping.md``. Opslag alleen; de flow zit in de services. Een
herroeping is het juridische spoor (wie, wat, wanneer ontvangen, bewijs van de
bevestiging); een ``Retour`` is het logistieke spoor dat er eventueel aan hangt.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.managers import TenantQuerySet


class HerroepingBron(models.TextChoices):
    HERROEPKNOP = "herroepknop", "Knop Herroepen"
    IETS_TERUGSTUREN = "iets_terugsturen", "Knop Iets terugsturen"


class Herroeping(models.Model):
    """Eén herroeping van (een deel van) een post-bestelling."""

    objects: models.Manager[Herroeping] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="herroepingen")
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="herroepingen")
    naam = models.CharField(max_length=200)
    email = models.EmailField(help_text="Zoals de klant het invulde.")
    ontvangen_op = models.DateTimeField(
        default=timezone.now, help_text="Server-tijd van ontvangst: het juridische tijdstip."
    )
    hele_bestelling = models.BooleanField(default=False)
    toelichting = models.TextField(max_length=1000, blank=True, default="")
    voor_verzending = models.BooleanField(default=False)
    bron = models.CharField(
        max_length=20, choices=HerroepingBron.choices, default=HerroepingBron.HERROEPKNOP
    )
    bevestiging_verstuurd_op = models.DateTimeField(null=True, blank=True)
    bevestiging_message_id = models.CharField(max_length=255, blank=True, default="")
    bakker_gemeld_op = models.DateTimeField(null=True, blank=True)
    verwerkt_op = models.DateTimeField(null=True, blank=True)
    verwerkt_door = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    retour = models.ForeignKey(
        "orders.Retour",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="herroepingen",
        help_text="Het logistieke spoor, als er iets teruggestuurd wordt.",
    )

    class Meta:
        indexes = [models.Index(fields=["tenant", "order"], name="herroeping_tenant_order")]

    def __str__(self) -> str:
        return f"Herroeping {self.pk} bij order {self.order_id}"

    def clean(self) -> None:
        if self.order_id and self.order.tenant_id != self.tenant_id:
            raise ValidationError("De herroeping hoort bij een order van een andere bakker.")
        if self.retour_id and self.retour is not None and self.retour.order_id != self.order_id:
            raise ValidationError("De retour hoort bij een andere bestelling.")


class HerroepingRegel(models.Model):
    """Wat er per orderregel herroepen wordt; de tenant volgt uit de herroeping."""

    herroeping = models.ForeignKey(Herroeping, on_delete=models.CASCADE, related_name="regels")
    # SET_NULL: de bakker mag een herroepen regel uit de bestelling halen (besluit 9a/1b);
    # naam en stukprijs blijven als bewijs op de herroepingsregel staan.
    orderregel = models.ForeignKey(
        "orders.OrderLine",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="herroepingregels",
    )
    aantal = models.PositiveIntegerField()
    product_naam = models.CharField(max_length=255, blank=True, default="")
    # Hoeveel er besteld was bij het herroepen: een latere verlaging van de orderregel telt als
    # uitgevoerd (de bakker haalde het eruit), zodat niets dubbel of te weinig telt.
    besteld_aantal = models.PositiveIntegerField(null=True, blank=True)
    stukprijs_incl = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    # Het regeltotaal incl. btw bij het herroepen (met een actiekorting erin): de hele regel terug
    # is exact dit bedrag, een deel naar rato (koude blik 17 nov). Leeg bij oudere regels.
    regeltotaal_incl = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(aantal__gt=0), name="herroepingregel_aantal_positief"
            ),
            models.UniqueConstraint(
                fields=["herroeping", "orderregel"], name="uniq_herroepingregel_per_regel"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.aantal}x orderregel {self.orderregel_id}"

    def clean(self) -> None:
        if (
            self.herroeping_id
            and self.orderregel is not None
            and self.orderregel.order_id != self.herroeping.order_id
        ):
            raise ValidationError("Deze regel hoort niet bij de bestelling van de herroeping.")
