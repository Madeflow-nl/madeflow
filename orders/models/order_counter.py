"""OrderCounter: atomaire teller voor ordernummers per prefix per jaar."""

from __future__ import annotations

from django.db import models


class OrderCounter(models.Model):
    """Atomaire teller voor ordernummers per prefix per jaar.

    Gebruik altijd via OrderCounter.next_number() binnen transaction.atomic().
    Patroon identiek aan InvoiceCounter.

    Scoped op (prefix, year) i.p.v. (tenant, prefix, year) omdat
    order_number een globale UNIQUE constraint heeft. Twee tenants met
    dezelfde prefix moeten dezelfde teller delen om duplicaten te voorkomen.
    """

    prefix = models.CharField(max_length=20)
    year = models.PositiveIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        app_label = "orders"
        constraints = [
            models.UniqueConstraint(
                fields=["prefix", "year"],
                name="unique_order_counter_per_prefix_year",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.prefix}-{self.year}: {self.last_number}"

    @classmethod
    def next_number(cls, prefix: str, year: int) -> int:
        """Atomair ophogen en teruggeven van volgend nummer.

        MOET aangeroepen worden binnen transaction.atomic().
        """
        counter, _created = cls.objects.select_for_update().get_or_create(
            prefix=prefix,
            year=year,
            defaults={"last_number": 0},
        )
        counter.last_number = models.F("last_number") + 1
        counter.save(update_fields=["last_number"])
        counter.refresh_from_db()
        return counter.last_number
