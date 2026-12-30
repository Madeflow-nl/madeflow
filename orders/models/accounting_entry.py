"""De boekingenlijst (ADR-0021): boekingsregel en verzendpoging, allebei alleen-toevoegen."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet

# Sessie-instelling waarmee de database een DELETE op de lijst toelaat. Alleen
# orders/services/accounting_entry_purge.py zet hem, voor het verwijderen van een hele
# bakkerij en de demo-reset.
ALLOW_DELETE_SETTING = "madeflow.allow_accounting_list_delete"


class AccountingListImmutable(Exception):
    """Poging om een rij van de boekingenlijst te wijzigen of te verwijderen."""


DAGOMZET_KINDS = ("daily_revenue", "correction")


class AccountingListQuerySet(TenantQuerySet):
    """De lijst kan alleen groeien: bulk wijzigen en verwijderen bestaan niet."""

    def dagomzet(self) -> AccountingListQuerySet:
        """Alleen dagomzet en correcties: hun bron is een dagomzet-rij (PLAN_KASLADES 6a).

        Een kastelling heeft eigen bronnummers; elke vraag naar dagomzetten loopt hierlangs, zodat
        een telling met hetzelfde nummer een dagomzet nooit raakt.
        """
        path = "kind__in" if self.model is AccountingEntry else "entry__kind__in"
        return self.filter(**{path: DAGOMZET_KINDS})

    def kastellingen(self) -> AccountingListQuerySet:
        """Alleen kastellingen (afdracht en kasverschil); bron is het id van de telling."""
        path = "kind" if self.model is AccountingEntry else "entry__kind"
        return self.filter(**{path: AccountingEntry.KIND_CASH_COUNT})

    def update(self, **kwargs: Any) -> int:
        raise AccountingListImmutable("Een rij van de boekingenlijst wijzigt nooit.")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AccountingListImmutable("Een rij van de boekingenlijst wordt nooit verwijderd.")


class _AppendOnly(models.Model):
    """Weigert opslaan van een bestaande rij en verwijderen; de database doet dat ook."""

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise AccountingListImmutable("Een rij van de boekingenlijst wijzigt nooit.")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise AccountingListImmutable("Een rij van de boekingenlijst wordt nooit verwijderd.")


class AccountingEntry(_AppendOnly):
    """Eén boekingsregel: wat er van een dagomzet of correctie geboekt moet worden.

    De sleutel is bakkerij, bron en volgnummer; de geldende regel van een bron is die met
    het hoogste volgnummer. De bron is het id van de dagomzet-rij als gewoon getal: de rij
    kan verdwijnen, de regel blijft. Er staat niets in dat verandert zonder dat de boeking
    verandert (geen namen, aantallen, omschrijving of status).
    """

    objects = AccountingListQuerySet.as_manager()

    KIND_DAILY_REVENUE = "daily_revenue"
    KIND_CORRECTION = "correction"
    KIND_CASH_COUNT = "cash_count"  # afdracht en kasverschil van een telling (PLAN_KASLADES)
    KIND_CHOICES = [
        (KIND_DAILY_REVENUE, "Dagomzet"),
        (KIND_CORRECTION, "Correctie"),
        (KIND_CASH_COUNT, "Kastelling"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.PROTECT, related_name="accounting_entries"
    )
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    source = models.BigIntegerField(
        help_text="Id van de dagomzet-rij, of van de telling bij een kastelling; geen databaserelatie."
    )
    sequence = models.PositiveIntegerField()
    withdrawn = models.BooleanField(
        default=False, help_text="Intrekregel: de dagomzet-rij bestaat niet meer, bedragen nul."
    )
    field_version = models.PositiveSmallIntegerField(
        help_text="Versie van de veldenlijst; een bron houdt de versie van zijn eerste regel."
    )
    revenue_date = models.DateField(help_text="Omzetdag.")
    booking_date = models.DateField(help_text="Boekdatum.")
    location_ref = models.BigIntegerField(
        null=True, blank=True, help_text="Id van de locatie; leeg bij geen locatie."
    )
    content = models.JSONField(
        help_text=(
            "Per grootboekrubriek en btw-tarief grondslag, btw en bedrag inclusief btw; "
            "per boekgroep het bedrag."
        )
    )
    total_incl_vat = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    fingerprint = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "source", "sequence"],
                condition=~models.Q(kind="cash_count"),
                name="accounting_entry_unique_sequence",
            ),
            models.UniqueConstraint(
                fields=["tenant", "source", "sequence"],
                condition=models.Q(kind="cash_count"),
                name="accounting_entry_unique_cash_count",
            ),
        ]
        indexes = [models.Index(fields=["tenant", "revenue_date"])]

    def __str__(self) -> str:
        return f"Boekingsregel {self.source}/{self.sequence} ({self.revenue_date})"


class AccountingDelivery(_AppendOnly):
    """Eén stap van een verzendpoging; de staat van een regel is haar laatste rij.

    Elke afloop verwijst naar haar eigen rij "gestart". De rij "gestart" bewaart de
    administratie en het dagboek waar de poging heen gaat.
    """

    objects = AccountingListQuerySet.as_manager()

    STATE_STARTED = "started"
    STATE_ARRIVED = "arrived"
    STATE_REFUSED = "refused"
    STATE_FAILED = "failed"
    STATE_UNKNOWN = "unknown"
    # Eindstand bij ontkoppelen (COMMIT_6d): de bakker boekt deze regel zelf, geen pakket meer.
    STATE_SELF_BOOKED = "self_booked"
    STATE_CHOICES = [
        (STATE_STARTED, "Gestart"),
        (STATE_ARRIVED, "Aangekomen"),
        (STATE_REFUSED, "Geweigerd"),
        (STATE_FAILED, "Mislukt"),
        (STATE_UNKNOWN, "Onbekend"),
        (STATE_SELF_BOOKED, "Zelf boeken"),
    ]

    REASON_OTHER_CONTENT = "other_content"
    REASON_CHOICES = [
        ("", "Geen"),
        (REASON_OTHER_CONTENT, "Andere inhoud"),
        ("refused_by_provider", "Geweigerd door het pakket"),
        ("access_denied", "Geen toegang"),
        ("not_sent", "Niet verstuurd"),
        ("no_answer", "Geen antwoord"),
        ("declared", "Met de hand verklaard"),
    ]

    ORIGIN_CHOICES = [
        ("night_run", "Nachtrun"),
        ("button", "Knop"),
        ("setup", "Inrichting"),
        ("admin", "Beheer"),
        ("disconnect", "Ontkoppelen"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.PROTECT, related_name="accounting_deliveries"
    )
    entry = models.ForeignKey(AccountingEntry, on_delete=models.PROTECT, related_name="deliveries")
    provider = models.CharField(max_length=20)
    administration = models.CharField(max_length=64, blank=True, default="")
    journal = models.CharField(max_length=64, blank=True, default="")
    state = models.CharField(max_length=20, choices=STATE_CHOICES)
    reason_code = models.CharField(max_length=30, choices=REASON_CHOICES, blank=True, default="")
    reason = models.TextField(blank=True, default="")
    reference = models.CharField(
        max_length=128, blank=True, default="", help_text="Kenmerk van het pakket."
    )
    booking = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            'Op een "gestart": de boeking zoals verstuurd (boekdatum en bedrag per sleutel), '
            "zodat teruglezen en eindtoets vergelijken met wat er echt heen ging."
        ),
    )
    started = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="outcomes",
        help_text='De eigen rij "gestart"; leeg bij een "gestart".',
    )
    origin = models.CharField(max_length=20, choices=ORIGIN_CHOICES)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.DO_NOTHING,
        # Geen databaserelatie: een gebruiker verwijderen mag deze rij niet wijzigen.
        db_constraint=False,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["tenant", "created_at"])]

    def __str__(self) -> str:
        return f"Verzendpoging regel {self.entry_id}: {self.state}"


class AccountingReadback(_AppendOnly):
    """Wat het pakket van een aangekomen boeking teruggaf (ADR-0021, aanvulling 26 nov 2026).

    Een nieuwe rij alleen als er iets veranderd is; de stand van een regel is haar laatste rij.
    Bewaart ook wat het pakket aan btw rekende: bij een inclusief-code rekent Exact zelf.
    """

    objects = AccountingListQuerySet.as_manager()

    STATUS_OPEN = "open"
    STATUS_PROCESSED = "processed"
    STATUS_GONE = "gone"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Open in het pakket"),
        (STATUS_PROCESSED, "Verwerkt"),
        (STATUS_GONE, "Verdwenen"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.PROTECT, related_name="accounting_readbacks"
    )
    entry = models.ForeignKey(AccountingEntry, on_delete=models.PROTECT, related_name="readbacks")
    provider = models.CharField(max_length=20)
    administration = models.CharField(max_length=64)
    reference = models.CharField(max_length=128, help_text="Kenmerk van de boeking in het pakket.")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    booking_date = models.DateField(null=True, blank=True)
    amounts = models.JSONField(
        default=dict, help_text="Per rekening en btw-code het bedrag inclusief btw, als tekst."
    )
    vat = models.JSONField(default=dict, help_text="Per btw-code de btw die het pakket rekende.")
    line_ids = models.JSONField(default=list, help_text="Id's van de regels in het pakket.")
    matches = models.BooleanField(help_text="Bedragen en boekdatum gelijk aan de boekingsregel.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["tenant", "entry"])]

    def __str__(self) -> str:
        return f"Teruglees regel {self.entry_id}: {self.status}"


class AccountingReadCursor(models.Model):
    """Tot waar het pakket per administratie is teruggelezen; de enige rij hier die wijzigt.

    Exact geeft een tijdstempel per regel en per verwijdering. Begint bij 1: de eerste nacht
    loopt de hele historie van de administratie langs, daarna alleen wat nieuw is.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="accounting_read_cursors"
    )
    provider = models.CharField(max_length=20)
    administration = models.CharField(max_length=64)
    lines_since = models.BigIntegerField(default=1)
    deleted_since = models.BigIntegerField(default=1)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "provider", "administration"],
                name="accounting_read_cursor_unique",
            )
        ]

    def __str__(self) -> str:
        return f"Teruglezen {self.provider} {self.administration}: {self.lines_since}"
