"""
Production batch and locking models.
"""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet

if TYPE_CHECKING:
    from django.contrib.auth.models import User

UserModel = get_user_model()


class ProductionBatch(models.Model):
    """
    Represents a locked production batch for a specific pickup date and location.

    When a batch is locked:
    - Current production totals are frozen
    - New WooCommerce changes for that date/location create adjustments
      instead of recalculating everything
    - This prevents race conditions and ensures production planning stability
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="production_batches",
        help_text="Tenant this batch belongs to.",
    )
    pickup_date = models.DateField(db_index=True, help_text="Date for this batch")
    pickup_location = models.ForeignKey(
        "orders.PickupLocation",
        on_delete=models.PROTECT,
        related_name="production_batches",
        null=True,
        blank=True,
        help_text="Location for this batch (null = all locations on this date)",
    )
    is_locked = models.BooleanField(
        default=False, db_index=True, help_text="Whether batch is locked (frozen totals)"
    )
    locked_at = models.DateTimeField(null=True, blank=True, help_text="When batch was locked")
    locked_by = models.ForeignKey(
        UserModel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="locked_batches",
        help_text="User who locked the batch",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [["tenant", "pickup_date", "pickup_location"]]
        ordering = ["-pickup_date", "pickup_location"]
        indexes = [
            models.Index(fields=["pickup_date"]),
            models.Index(fields=["pickup_location"]),
            models.Index(fields=["is_locked"]),
            models.Index(fields=["pickup_date", "pickup_location"]),
        ]
        verbose_name_plural = "Production Batches"

    def __str__(self) -> str:
        location_str = str(self.pickup_location) if self.pickup_location else "All Locations"
        status = "🔒 Locked" if self.is_locked else "Open"
        return f"{self.pickup_date} - {location_str} ({status})"

    def lock(self, user: User) -> None:
        """
        Lock this batch, freezing current production totals.

        When locked, new WooCommerce changes will create adjustments
        instead of recalculating everything.
        """
        from django.utils import timezone

        self.is_locked = True
        self.locked_at = timezone.now()
        self.locked_by = user
        self.save()

    def unlock(self) -> None:
        """Unlock this batch, allowing recalculation."""
        self.is_locked = False
        self.locked_at = None
        self.locked_by = None
        self.save()

    def clean(self) -> None:
        """Validate that locked batches have locked_at and locked_by."""
        if self.is_locked and not self.locked_at:
            raise ValidationError(
                "Locked batches must have a locked_at timestamp. "
                "Use the lock() method instead of setting is_locked directly."
            )


class StockProduction(models.Model):
    """
    Extra productie voor winkelvoorraad, los van bestellingen.

    Per product per productiedatum kan de bakker een hoeveelheid opgeven
    die naast de bestelde aantallen geproduceerd moet worden.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="stock_productions",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="stock_productions",
    )
    production_date = models.DateField(
        db_index=True,
        help_text="Datum waarop dit geproduceerd moet worden",
    )
    quantity = models.PositiveIntegerField(
        help_text="Aantal stuks voor winkelvoorraad",
    )
    note = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Optionele toelichting",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [["tenant", "product", "production_date"]]
        ordering = ["production_date", "product__name"]
        indexes = [
            models.Index(fields=["production_date"]),
            models.Index(fields=["tenant", "production_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.product.name} x{self.quantity} ({self.production_date})"


class CorrectieRichting(models.TextChoices):
    """Richting van een voorraad-correctie."""

    DERVING = "derving", "Derving"
    BIJGEMAAKT = "bijgemaakt", "Bijgemaakt"
    GEEN = "geen", "Geen wijziging"


class StockCorrection(models.Model):
    """Ijkpunt-correctie op de geschatte voorraad van een maak-artikel.

    De bakker zet de geschatte stand naar de werkelijke; het verschil omlaag is
    derving (op artikel-niveau, nooit grondstof-boeking), omhoog is bijgemaakt.
    Elke correctie is meteen het ijkpunt waarvandaan het saldo verder telt en
    voedt het derving-cijfer (aggregatie per ``product``, zie
    ``kassa/services/derving.py``); daarom mag ``recipe`` leeg zijn voor een
    ingekocht artikel zonder recept.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="stock_corrections",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="stock_corrections",
    )
    recipe = models.ForeignKey(
        "recipes.Recipe",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stock_corrections",
        help_text=(
            "Snapshot van het maak-artikel op moment van corrigeren. Leeg bij een "
            "ingekocht artikel zonder recept (product-opt-in)."
        ),
    )
    correction_date = models.DateField(
        db_index=True,
        help_text="Dag waarop de bakker de stand telde.",
    )
    geschatte_stand = models.IntegerField(
        help_text="Server-berekende schatting op de teldag (ijkpunt + beweging).",
    )
    gecorrigeerde_stand = models.PositiveIntegerField(
        help_text="Werkelijke stand die de bakker opgeeft.",
    )
    verschil = models.IntegerField(
        help_text="gecorrigeerde_stand - geschatte_stand (negatief = derving).",
    )
    richting = models.CharField(
        max_length=12,
        choices=CorrectieRichting.choices,
        help_text="Afgeleid uit het teken van verschil.",
    )
    note = models.CharField(max_length=200, blank=True, default="")
    actor = models.ForeignKey(
        UserModel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_corrections",
        help_text="User die de correctie boekte.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-correction_date", "-created_at"]
        indexes = [
            models.Index(fields=["tenant", "product", "correction_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.product.name}: {self.geschatte_stand} -> {self.gecorrigeerde_stand} ({self.correction_date})"


class OvenScreenDevice(models.Model):
    """Intrekbare machinecredential voor een oven-productiescherm.

    Alleen de SHA-256-hash van het hoge-entropiesecret wordt opgeslagen. Het
    model bevat bewust geen medewerker, sessie, kassagegevens of gebruiksdata.
    Intrekken zet ``revoked_at``; de rij blijft bestaan als auditmetadata.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="oven_screen_devices",
    )
    label = models.CharField(
        max_length=120,
        help_text="Niet-persoonlijke operatornaam voor de fysieke ovenwekker.",
    )
    token_hash = models.CharField(
        max_length=64,
        unique=True,
        help_text="SHA-256-hash van het devicecredential; nooit het ruwe secret.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Gezet zodra het credential is ingetrokken; de rij blijft bewaard.",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "token_hash", "revoked_at"]),
        ]

    def __str__(self) -> str:
        state = "ingetrokken" if self.revoked_at else "actief"
        return f"OvenScreenDevice {self.label} ({state})"

    def __repr__(self) -> str:
        state = "revoked" if self.revoked_at else "active"
        return (
            f"<OvenScreenDevice id={self.pk!r} tenant_id={self.tenant_id!r} "
            f"label={self.label!r} state={state}>"
        )


class Weekdag(models.IntegerChoices):
    """Weekdag zoals ``date.weekday()``: maandag is 0."""

    MAANDAG = 0, "maandag"
    DINSDAG = 1, "dinsdag"
    WOENSDAG = 2, "woensdag"
    DONDERDAG = 3, "donderdag"
    VRIJDAG = 4, "vrijdag"
    ZATERDAG = 5, "zaterdag"
    ZONDAG = 6, "zondag"


def _standaard_vastlegtijd() -> time:
    return time(6, 0)


class BereidingsGroep(models.Model):
    """Een bereidingsdag waarop deeg wordt gemaakt voor meerdere verkoopdagen.

    Op ``vastlegtijd`` van de bereidingsdag ligt het deeg vast: daarna gaat een
    nieuwe bestelling van de winkel-extra af in plaats van de baklijst te
    verhogen. Zonder groep verandert er niets. Zie ``docs/features/winkelpot.md``.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="bereidingsgroepen",
    )
    bereidingsweekdag = models.PositiveSmallIntegerField(
        choices=Weekdag.choices,
        help_text="Dag waarop het deeg wordt gemaakt.",
    )
    vastlegtijd = models.TimeField(
        default=_standaard_vastlegtijd,
        help_text="Lokale tijd op de bereidingsdag waarop het deeg vastligt.",
    )
    actief = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["bereidingsweekdag"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "bereidingsweekdag"],
                name="bereidingsgroep_uniek_per_weekdag",
            ),
            models.CheckConstraint(
                condition=models.Q(bereidingsweekdag__gte=0, bereidingsweekdag__lte=6),
                name="bereidingsgroep_weekdag_geldig",
            ),
        ]
        verbose_name_plural = "Bereidingsgroepen"

    def __str__(self) -> str:
        return f"Bereiding op {self.get_bereidingsweekdag_display()}"


class BereidingsVerkoopdag(models.Model):
    """Een verkoopweekdag die uit het deeg van een bereidingsgroep bakt.

    Een verkoopweekdag hoort per bakkerij bij hooguit een groep, ook als die
    groep uit staat: zo kan een dag nooit bij twee bereidingen tegelijk horen.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="bereidingsverkoopdagen",
    )
    groep = models.ForeignKey(
        BereidingsGroep,
        on_delete=models.CASCADE,
        related_name="verkoopdagen",
    )
    weekdag = models.PositiveSmallIntegerField(choices=Weekdag.choices)

    class Meta:
        ordering = ["groep", "weekdag"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "weekdag"],
                name="bereidingsverkoopdag_uniek_per_weekdag",
            ),
            models.CheckConstraint(
                condition=models.Q(weekdag__gte=0, weekdag__lte=6),
                name="bereidingsverkoopdag_weekdag_geldig",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_weekdag_display()} uit {self.groep}"

    def clean(self) -> None:
        if self.groep_id and self.tenant_id and self.groep.tenant_id != self.tenant_id:
            raise ValidationError("De groep hoort bij een andere bakkerij.")


class WinkelBodem(models.Model):
    """Minimum dat een eerdere verkoopdag voor de eigen winkel houdt.

    Een latere dag van dezelfde bereidingsgroep mag uit de winkel-extra van een
    eerdere dag putten tot deze bodem. Ontbreekt de rij, dan wordt er voor dit
    product niet geleend.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="winkelbodems",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="winkelbodems",
    )
    minimum = models.PositiveIntegerField(
        help_text="Aantal dat de eerdere dag minstens voor de winkel houdt.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["product__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "product"],
                name="winkelbodem_uniek_per_product",
            ),
        ]
        verbose_name_plural = "Winkelbodems"

    def __str__(self) -> str:
        return f"{self.product.name}: minstens {self.minimum}"

    def clean(self) -> None:
        if self.product_id and self.tenant_id and self.product.tenant_id != self.tenant_id:
            raise ValidationError("Het product hoort bij een andere bakkerij.")


class BereidingVastlegging(models.Model):
    """Markeert dat het deeg van een bereidingsdatum is vastgelegd.

    Een rij per groep en bereidingsdatum. Bestaat ze, dan zijn de standen voor
    de verkoopdatums van die bereiding geschreven en verandert een latere run
    er niets meer aan.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="bereidingsvastleggingen",
    )
    groep = models.ForeignKey(
        BereidingsGroep,
        on_delete=models.CASCADE,
        related_name="vastleggingen",
    )
    bereidingsdatum = models.DateField(db_index=True)
    vastgelegd_op = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-bereidingsdatum"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "groep", "bereidingsdatum"],
                name="bereidingvastlegging_uniek_per_datum",
            ),
        ]
        verbose_name_plural = "Bereidingsvastleggingen"

    def __str__(self) -> str:
        return f"{self.groep} vastgelegd voor {self.bereidingsdatum}"


class BereidStand(models.Model):
    """Het vastgelegde baktotaal van een product op een verkoopdatum.

    Besteld plus winkel-extra op het vastlegmoment. Alleen producten met een
    totaal boven nul krijgen een rij; een product zonder rij valt buiten de
    bereide laag en gedraagt zich als voorheen.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="bereide_standen",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="bereide_standen",
    )
    verkoopdatum = models.DateField(db_index=True)
    aantal = models.PositiveIntegerField(
        help_text="Deegstukken voor deze verkoopdatum: besteld plus winkel-extra.",
    )
    vastgelegd_op = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["verkoopdatum", "product__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "product", "verkoopdatum"],
                name="bereidstand_uniek_per_product_datum",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "verkoopdatum"]),
        ]
        verbose_name_plural = "Bereide standen"

    def __str__(self) -> str:
        return f"{self.product.name} x{self.aantal} ({self.verkoopdatum})"


class GemeldeBak(models.Model):
    """Een afgeronde bak zoals de ovenwekker hem meldde (ADR-0017).

    Een rij per bak; ``bak_id`` kiest het apparaat en is uniek per bakkerij,
    zodat opnieuw sturen na een netwerkstoring niet dubbel telt. De som per
    product en bakdatum is wat er echt gebakken is. Geen medewerker, geen vrije
    tekst.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="gemelde_bakken",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="gemelde_bakken",
    )
    bakdatum = models.DateField(
        db_index=True,
        help_text="Lokale datum waarop de bak is afgerond.",
    )
    aantal = models.PositiveIntegerField(help_text="Aantal stuks uit deze bak.")
    bak_id = models.CharField(
        max_length=64,
        help_text="Door het apparaat gekozen kenmerk van de bak; uniek per bakkerij.",
    )
    afgerond_op = models.DateTimeField(help_text="Tijdstip waarop de bak is afgerond.")
    device = models.ForeignKey(
        OvenScreenDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gemelde_bakken",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-afgerond_op"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "bak_id"],
                name="gemeldebak_uniek_per_bak_id",
            ),
            models.CheckConstraint(
                condition=models.Q(aantal__gte=1),
                name="gemeldebak_aantal_positief",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "bakdatum", "product"]),
        ]
        verbose_name_plural = "Gemelde bakken"

    def __str__(self) -> str:
        return f"{self.product.name} x{self.aantal} ({self.bakdatum})"


class ReserveringUitkomst(models.TextChoices):
    """Waar een online reservering uit 'Vandaag nog te koop' staat."""

    VASTGELEGD = "vastgelegd", "Vastgelegd, wacht op betaling"
    BETAALD = "betaald", "Betaald, ligt apart"
    VERLOPEN = "verlopen", "Niet betaald, weer vrij"
    TERUGBETAALD = "terugbetaald", "Betaald maar op, teruggestort"


class OnlineReservering(models.Model):
    """Een reservering uit het venster 'Vandaag nog te koop' (reserveer direct).

    Bij een order die nog op betaling wacht. Tot ``vast_tot`` telt het brood in de
    winkelstand als gereserveerd; daarna niet meer, zonder opruimtaak. De kassa
    toont een betaalde of teruggestorte reservering tot iemand hem als gezien
    markeert. Zie ``docs/features/reserveer-direct.md``.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="online_reserveringen",
    )
    order = models.OneToOneField(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="online_reservering",
    )
    vast_tot = models.DateTimeField(
        help_text="Tot dit moment ligt het brood vast terwijl de klant betaalt.",
    )
    uitkomst = models.CharField(
        max_length=16,
        choices=ReserveringUitkomst.choices,
        default=ReserveringUitkomst.VASTGELEGD,
    )
    kassa_gezien_op = models.DateTimeField(null=True, blank=True)
    kassa_gezien_door = models.ForeignKey(
        UserModel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    aangemaakt_op = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["aangemaakt_op"]
        indexes = [
            models.Index(fields=["tenant", "kassa_gezien_op"]),
            models.Index(fields=["tenant", "vast_tot"]),
        ]
        verbose_name_plural = "Online reserveringen"

    def __str__(self) -> str:
        return f"Reservering {self.order_id} ({self.uitkomst})"

    def clean(self) -> None:
        """Order en reservering horen bij dezelfde bakkerij (fail-closed)."""
        super().clean()
        if self.order_id and self.tenant_id and self.order.tenant_id != self.tenant_id:
            raise ValidationError("De order hoort bij een andere bakkerij.")
