"""Retour per post: aanmelding, regels en de eenmalige retourcode (docs/features/retour.md).

Los van de toonbank-retour (``docs/features/kassa-retour.md``). Opslag alleen; de flow
zit in de services. ``RetourCode`` bewaart nooit de leesbare code, alleen een digest
over tenant plus code (zelfde patroon als ``gifts.models.GiftGrant``).
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet


class RetourStatus(models.TextChoices):
    AANGEMELD = "aangemeld", "Aangemeld"
    BETAALD = "betaald", "Betaald"
    LABEL_VERSTUURD = "label_verstuurd", "Label verstuurd"
    ONDERWEG = "onderweg", "Onderweg"
    ONTVANGEN = "ontvangen", "Ontvangen"
    TERUGBETAALD = "terugbetaald", "Terugbetaald"
    GEANNULEERD = "geannuleerd", "Geannuleerd"


class RetourCode(models.Model):
    """Eenmalige code voor een gratis retour; alleen de digest staat in de database."""

    objects: models.Manager[RetourCode] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="retourcodes")
    order = models.ForeignKey("orders.Order", on_delete=models.CASCADE, related_name="retourcodes")
    code_digest = models.CharField(max_length=64)
    geldig_tot = models.DateTimeField()
    gebruikt_op = models.DateTimeField(null=True, blank=True)
    aangemaakt_door = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    bericht = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code_digest"], name="uniq_retourcode_digest")
        ]

    def __str__(self) -> str:
        return f"Retourcode bij order {self.order_id}"

    def clean(self) -> None:
        if self.order_id and self.order.tenant_id != self.tenant_id:
            raise ValidationError("De retourcode hoort bij een order van een andere bakker.")


class Retour(models.Model):
    """Eén retour-aanmelding bij een post-bestelling."""

    objects: models.Manager[Retour] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="retouren")
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="retouren")
    status = models.CharField(
        max_length=20, choices=RetourStatus.choices, default=RetourStatus.AANGEMELD
    )
    reden = models.TextField(max_length=1000, blank=True, default="")
    gratis = models.BooleanField(default=False)
    code = models.ForeignKey(
        RetourCode, on_delete=models.PROTECT, null=True, blank=True, related_name="retouren"
    )
    zending = models.ForeignKey(
        "integrations.Zending",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="retouren",
    )
    labelorder = models.OneToOneField(
        "orders.Order",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="label_voor_retour",
        help_text="Kleine eigen bestelling voor het betaalde retourlabel (besluit 1a, COMMIT_26).",
    )
    labelfactuur = models.ForeignKey(
        "orders.Invoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="retouren_als_labelfactuur",
    )
    creditfactuur = models.ForeignKey(
        "orders.Invoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="retouren_als_creditfactuur",
    )
    aangemeld_op = models.DateTimeField(auto_now_add=True)
    ontvangen_op = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "status"], name="retour_tenant_status")]

    def __str__(self) -> str:
        return f"Retour {self.pk} bij order {self.order_id}"

    def clean(self) -> None:
        if self.order_id and self.order.tenant_id != self.tenant_id:
            raise ValidationError("De retour hoort bij een order van een andere bakker.")
        if self.code_id and self.code is not None and self.code.order_id != self.order_id:
            raise ValidationError("De retourcode hoort bij een andere bestelling.")


class RetourRegel(models.Model):
    """Wat er per orderregel terugkomt; de tenant volgt uit de retour."""

    retour = models.ForeignKey(Retour, on_delete=models.CASCADE, related_name="regels")
    orderregel = models.ForeignKey(
        "orders.OrderLine", on_delete=models.PROTECT, related_name="retourregels"
    )
    aantal = models.PositiveIntegerField()
    terug_in_verkoop = models.BooleanField(default=False)
    ontvangen_aantal = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(aantal__gt=0), name="retourregel_aantal_positief"
            ),
            models.UniqueConstraint(
                fields=["retour", "orderregel"], name="uniq_retourregel_per_regel"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.aantal}x orderregel {self.orderregel_id}"

    def clean(self) -> None:
        if (
            self.retour_id
            and self.orderregel_id
            and self.orderregel.order_id != self.retour.order_id
        ):
            raise ValidationError("Deze regel hoort niet bij de bestelling van de retour.")
