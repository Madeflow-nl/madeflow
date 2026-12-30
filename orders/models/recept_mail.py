"""Verstuurde recept-mails: een mail per digitale orderregel.

Elke rij is één verstuurde mail met de pdf van een digitaal product als
bijlage. De tabel doet twee dingen: idempotentie (per orderregel maar één mail
van soort ``bestelling``, ook als de betaal-webhook twee keer vuurt) en de
daggrens tegen misbruik (bestellingen plus "Mail opnieuw" per e-mailadres).
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class ReceptMailSoort(models.TextChoices):
    BESTELLING = "bestelling", "Bij de bestelling"
    OPNIEUW = "opnieuw", "Mail opnieuw"


class ReceptMail(models.Model):
    """Eén verstuurde recept-mail (pdf als bijlage) bij een digitale orderregel."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="recept_mails",
    )
    order_line = models.ForeignKey(
        "orders.OrderLine",
        on_delete=models.CASCADE,
        related_name="recept_mails",
    )
    email = models.EmailField(help_text="Adres waar de mail heen ging (voor de daggrens).")
    soort = models.CharField(max_length=12, choices=ReceptMailSoort.choices)
    verstuurd_op = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-verstuurd_op"]
        indexes = [
            models.Index(fields=["tenant", "email", "verstuurd_op"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["order_line"],
                condition=models.Q(soort="bestelling"),
                name="orders_receptmail_een_per_regel_bij_bestelling",
            ),
        ]

    def __str__(self) -> str:
        return f"Recept-mail {self.soort} regel {self.order_line_id} naar {self.email}"
