"""Keuzelijst en de koppeling aan een product (ADR-0025, docs/features/keuzelijsten.md).

Elke vraag bij een product is een keuzelijst: een lijst keuzes (``ProductOption``) met per keuze
een naam, een meerprijs per prijscategorie en optioneel een getal. Een lijst wordt gedeeld tussen
producten; hoeveel keuzes er moeten, staat op de koppeling (``ProductKeuzelijst``).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.managers import TenantQuerySet

from .option import ProductOption


class Keuzelijst(models.Model):
    """Een lijst keuzes van één zaak; de naam is het label in kassa en rapport."""

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="keuzelijsten")
    naam = models.CharField(max_length=100)
    volgorde = models.PositiveIntegerField(default=0)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "products"
        ordering = ["volgorde", "naam", "id"]

    def __str__(self) -> str:
        return self.naam


class ProductKeuzelijst(models.Model):
    """Koppeling product en lijst: hoeveel keuzes er moeten en waar ze verschijnen."""

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="product_keuzelijsten"
    )
    product = models.ForeignKey(
        "products.Product", on_delete=models.CASCADE, related_name="keuzelijst_koppelingen"
    )
    lijst = models.ForeignKey(Keuzelijst, on_delete=models.CASCADE, related_name="koppelingen")
    min = models.PositiveSmallIntegerField(default=0, help_text=_("Minimaal aantal keuzes."))
    max = models.PositiveSmallIntegerField(default=1, help_text=_("Maximaal aantal keuzes."))
    herhaling_mag = models.BooleanField(
        default=False, help_text=_("Dezelfde keuze mag vaker gekozen worden.")
    )
    volgorde = models.PositiveIntegerField(default=0)
    op_klantbon = models.BooleanField(
        default=True, help_text=_("Uit: de keuzes staan alleen op de productiebon.")
    )
    niet_aan_balie = models.BooleanField(
        default=False, help_text=_("Een balietoestel slaat deze lijst over.")
    )

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "products"
        ordering = ["volgorde", "id"]
        constraints = [
            models.UniqueConstraint(fields=["product", "lijst"], name="uniq_product_keuzelijst"),
            models.CheckConstraint(
                condition=models.Q(max__gte=1), name="keuzelijst_max_minstens_1"
            ),
            models.CheckConstraint(
                condition=models.Q(min__lte=models.F("max")), name="keuzelijst_min_niet_boven_max"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.product_id} - {self.lijst_id} ({self.min}-{self.max})"

    def clean(self) -> None:
        super().clean()
        if self.max < 1:
            raise ValidationError({"max": _("Maximaal moet minstens 1 zijn.")})
        if self.min > self.max:
            raise ValidationError({"min": _("Minimaal mag niet groter zijn dan maximaal.")})
        tenants = {self.tenant_id, self.product.tenant_id, self.lijst.tenant_id}
        if len(tenants) != 1:
            raise ValidationError(_("Product en keuzelijst horen bij een andere bakkerij."))


OPTIELIJST_NAAM = "Opties"


def koppel_aan_optielijst(keuze: ProductOption) -> None:
    """Zet een keuze zonder lijst in de lijst "Opties" van zijn product (ADR-0025 Regel 6).

    Bestaande schrijvers (optie-API, demo-data, copy-tenant) maken een optie nog met alleen een
    product. Die komt in dezelfde lijst als de andere opties van dat product; ontbreekt die, dan
    ontstaat er een met koppeling ``min 0``. ``max`` groeit mee met het aantal keuzes, zodat elke
    combinatie kiesbaar blijft zoals bij de oude opties.
    """
    product = keuze.product
    if product is None:
        raise ValidationError(_("Een keuze hoort in een keuzelijst."))
    buur = (
        ProductOption.objects.filter(product=product, lijst__isnull=False)
        .select_related("lijst")
        .first()
    )
    if buur is not None and buur.lijst is not None:
        keuze.lijst = buur.lijst
        return
    keuze.lijst = Keuzelijst.objects.create(tenant_id=product.tenant_id, naam=OPTIELIJST_NAAM)
    ProductKeuzelijst.objects.create(
        tenant_id=product.tenant_id, product=product, lijst=keuze.lijst, min=0, max=1
    )


def verruim_optielijst(keuze: ProductOption) -> None:
    """Laat ``max`` van de koppeling(en) met het product meegroeien met het aantal keuzes."""
    aantal = ProductOption.objects.filter(lijst_id=keuze.lijst_id).count()
    ProductKeuzelijst.objects.filter(
        tenant_id=keuze.lijst.tenant_id,
        lijst_id=keuze.lijst_id,
        product=keuze.product,
        max__lt=aantal,
    ).update(max=aantal)
