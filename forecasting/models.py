from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class Demand(models.Model):
    """Historische vraag per (dag, segment, product) voor de vraagvoorspeller.

    Eén rij = het aantal stuks vraag op een bak-/afhaaldag, uitgesplitst naar
    klantsegment en (waar bekend) product. Gevoed door twee bronnen die elkaar
    niet overlappen (`source`): de eenmalige WooCommerce-seed (COMMIT_6, altijd
    segment=onbekend) en de doorlopende MadeFlow-aggregatie (segment uit
    ``Customer.is_business``). Vrije regels zonder catalogusproduct komen binnen
    als ``product=NULL`` met ``product_naam`` als tekst-fallback.
    """

    class Segment(models.TextChoices):
        PARTICULIER = "particulier", "Particulier"
        ZAKELIJK = "zakelijk", "Zakelijk"
        ONBEKEND = "onbekend", "Onbekend"

    class Source(models.TextChoices):
        WOOCOMMERCE_IMPORT = "woocommerce_import", "WooCommerce-import"
        MADEFLOW = "madeflow", "MadeFlow"

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="forecasting_demand",
    )
    date = models.DateField(
        db_index=True,
        help_text="De echte bak-/afhaaldag waarop de vraag valt.",
    )
    segment = models.CharField(
        max_length=12,
        choices=Segment.choices,
        help_text="Klantsegment; onbekend voor bronnen zonder betrouwbare B2B-classificatie.",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="forecasting_demand",
        help_text="Catalogusproduct, of NULL voor een vrije regel / onmatchbare import-regel.",
    )
    product_naam = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Tekst-fallback voor de productnaam bij product=NULL (import-regel).",
    )
    qty = models.PositiveIntegerField(
        help_text="Aantal stuks vraag op deze (dag, segment, product).",
    )
    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        help_text="Herkomst van de rij; bronnen overlappen niet en worden opgeteld.",
    )

    class Meta:
        db_table = "forecasting_demand"
        ordering = ["-date", "segment"]
        indexes = [
            models.Index(fields=["tenant", "date", "segment"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "date", "segment", "product", "product_naam", "source"],
                name="uniq_forecasting_demand_row",
                nulls_distinct=False,
            ),
        ]

    def __str__(self) -> str:
        label = self.product.name if self.product else (self.product_naam or "onbekend product")
        return f"{self.date} {self.segment} {label}: {self.qty}"


class Event(models.Model):
    """Bekende afwijkende dag(en) die de vraag beïnvloeden (marktdag, open dag, actie).

    Datalaag voor de vraagvoorspeller: de baseline kan een event-dag anders behandelen
    of als anomalie uit het basisgemiddelde houden. Fase 1 is alleen-lezen; de bakker
    voert events voorlopig via de Django-admin in (invoer-UI is een follow-up).
    """

    class Effect(models.TextChoices):
        HOGER = "hoger", "Hoger dan normaal"
        LAGER = "lager", "Lager dan normaal"
        ONBEKEND = "onbekend", "Onbekend"

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="forecasting_events",
    )
    start_date = models.DateField(help_text="Eerste dag waarop het event speelt.")
    end_date = models.DateField(help_text="Laatste dag (inclusief); gelijk aan start voor 1 dag.")
    label = models.CharField(
        max_length=200,
        help_text="Korte omschrijving (bijv. 'marktdag', 'open dag', 'dorpsfeest').",
    )
    verwacht_effect = models.CharField(
        max_length=10,
        choices=Effect.choices,
        default=Effect.ONBEKEND,
        help_text="Verwachte richting van het effect op de vraag.",
    )
    is_anomalie = models.BooleanField(
        default=False,
        help_text=(
            "Uitschieter: houd deze dag(en) uit het leren/fitten van de baseline "
            "(bijv. eenmalige piek door een krant/influencer)."
        ),
    )

    class Meta:
        db_table = "forecasting_event"
        ordering = ["-start_date"]
        indexes = [
            models.Index(fields=["tenant", "start_date", "end_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.label} ({self.start_date} - {self.end_date})"


class DailyForecast(models.Model):
    """Voorspelde vraag per (dag, segment) voor de vraagvoorspeller.

    Uitvoer van de baseline-engine. Per dag zijn er rijen voor de segmenten die de
    engine voorspelt (particulier, zakelijk); het dagtotaal is hun som. ``predicted_low``
    en ``predicted_high`` vormen de bandbreedte (in COMMIT_8 nog gelijk aan
    ``predicted_qty``; de echte band komt in COMMIT_10). ``actual_qty`` wordt later
    (COMMIT_11) teruggevuld met de gerealiseerde vraag voor voorspeld-vs-werkelijk.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="forecasting_forecasts",
    )
    date = models.DateField(db_index=True, help_text="De bak-/afhaaldag die voorspeld wordt.")
    segment = models.CharField(
        max_length=12,
        choices=Demand.Segment.choices,
        help_text="Klantsegment van deze voorspelling.",
    )
    predicted_qty = models.FloatField(help_text="Voorspeld aantal stuks (puntschatting).")
    predicted_low = models.FloatField(help_text="Ondergrens van de bandbreedte.")
    predicted_high = models.FloatField(help_text="Bovengrens van de bandbreedte.")
    confidence = models.FloatField(
        default=0.0,
        help_text="Vertrouwen in de voorspelling (0..1); laag bij dunne historie.",
    )
    model_version = models.CharField(
        max_length=32,
        help_text="Versie van de baseline-engine die deze rij produceerde.",
    )
    actual_qty = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Gerealiseerde vraag (later teruggevuld voor voorspeld-vs-werkelijk).",
    )

    class Meta:
        db_table = "forecasting_dailyforecast"
        ordering = ["date", "segment"]
        indexes = [
            models.Index(fields=["tenant", "date", "segment"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "date", "segment", "model_version"],
                name="uniq_forecasting_dailyforecast_row",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.date} {self.segment}: {self.predicted_qty:.1f}"
