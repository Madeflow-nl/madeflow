"""
Models for the recipes app.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet
from core.models import Tenant

from .constants import (
    ComponentRole,
    IngredientCategory,
    IngredientUnit,
    InputMode,
    Rekenwijze,
    Uitgang,
    VoorraadEenheid,
)
from .models_convention import (  # noqa: F401  registreert de conventie-modellen
    BakerRecipeConvention,
    GoldenConventionCase,
)
from .models_import import RecipeImport  # noqa: F401  registreert RecipeImport onder de recipes-app
from .models_versie import (  # noqa: F401  registreert RecipeVersion (ADR-0023)
    RecipeVersion,
    RecipeVersionStatus,
)


class Ingredient(models.Model):
    """
    An ingredient that can be used in recipes.
    Tenant-scoped: each tenant has their own set of ingredients.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="ingredients",
    )
    name = models.CharField(max_length=200)
    category = models.CharField(
        max_length=20,
        choices=IngredientCategory.CHOICES,
        default=IngredientCategory.OVERIG,
    )
    unit = models.CharField(
        max_length=10,
        choices=IngredientUnit.CHOICES,
        default=IngredientUnit.DEFAULT,
    )
    cost_per_kg = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Cost per kilogram",
    )
    allergens = models.JSONField(
        default=list,
        blank=True,
        help_text="List of allergens",
    )
    allergen_free = models.BooleanField(
        default=False,
        help_text="Bewust geen allergenen - ingrediënt is gecontroleerd",
    )
    allergenen_onbevestigd = models.BooleanField(
        default=False,
        # Ook in de database: oude code in het deploy-venster laat het veld weg (koude blik
        # ecee1cee7, L1; zoals core 0122).
        db_default=False,
        help_text=(
            "Allergenen zijn nog door niemand bevestigd (gok uit de naam of een stille aanmaak "
            "via import of pakbon). Telt mee voor Aandacht nodig; bevestigen zet dit uit."
        ),
    )
    is_organic = models.BooleanField(
        default=False,
        help_text="Biologisch ingrediënt (SKAL) - stuurt de bio-massabalans",
    )
    gewicht_per_stuk_g = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
        help_text=(
            "Standaardgewicht per stuk in gram (voorraadprofiel voor stuks-ingredienten "
            "zoals eieren); leeg = puur stuks zonder massa."
        ),
    )
    telt_in_massabalans_als = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="massabalans_delen",
        help_text=(
            "Het ingekochte ingrediënt waar dit deel van is (eigeel en eiwit -> eieren). "
            "Verbruik, inkoop en telling tellen in de massabalans en de trace bij dat "
            "ingrediënt; recepten, declaratie en kostprijs veranderen niet."
        ),
    )
    # Big 7 nutrition values per 100g (EU 1169/2011)
    energy_kj = models.DecimalField(
        max_digits=7,
        decimal_places=0,
        null=True,
        blank=True,
        help_text="Energie in kJ per 100g",
    )
    fat = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Vetten in g per 100g",
    )
    saturated_fat = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Waarvan verzadigd vet in g per 100g",
    )
    carbohydrates = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Koolhydraten in g per 100g",
    )
    sugars = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Waarvan suikers in g per 100g",
    )
    fibre = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Vezels in g per 100g",
    )
    protein = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Eiwitten in g per 100g",
    )
    salt = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Zout in g per 100g",
    )

    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("tenant", "name")]
        indexes = [
            models.Index(fields=["tenant", "name"]),
        ]
        ordering = ["sort_order", "name"]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        """Een deel wijst naar een echt ingekocht ingrediënt van dezelfde bakkerij.

        Geen ketens (het doel mag zelf geen deel zijn) en nooit naar zichzelf: de
        massabalans telt precies één stap door, dus een keten zou verbruik laten verdwijnen.
        """
        super().clean()
        doel = self.telt_in_massabalans_als
        if doel is None:
            return
        if self.pk is not None and doel.pk == self.pk:
            raise ValidationError(
                {"telt_in_massabalans_als": "Een ingrediënt kan niet als zichzelf tellen."}
            )
        if doel.tenant_id != self.tenant_id:
            raise ValidationError(
                {"telt_in_massabalans_als": "Kies een ingrediënt van dezelfde bakkerij."}
            )
        if doel.telt_in_massabalans_als_id is not None:
            raise ValidationError(
                {"telt_in_massabalans_als": "Kies het ingekochte ingrediënt zelf, geen deel ervan."}
            )
        if self.pk is not None and self.massabalans_delen.exists():
            raise ValidationError(
                {
                    "telt_in_massabalans_als": "Dit ingrediënt heeft zelf delen en kan geen deel zijn."
                }
            )


class RecipeCategory(models.Model):
    """
    Category for grouping recipes (e.g. Brood, Gebak, Zoet).
    Tenant-scoped: each tenant defines their own categories.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="recipe_categories",
    )
    name = models.CharField(max_length=50)
    color = models.CharField(max_length=7, default="#9a8d7e")
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "name"]
        unique_together = [("tenant", "name")]
        verbose_name_plural = "recipe categories"

    def __str__(self) -> str:
        return self.name


class Recipe(models.Model):
    """
    A recipe belonging to a tenant.
    Can be composed of other recipes via RecipeComposition.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="recipes",
    )
    name = models.CharField(max_length=200)
    category = models.ForeignKey(
        "RecipeCategory",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="recipes",
    )
    prep_time_hours = models.IntegerField(
        null=True,
        blank=True,
        help_text="Preparation time in hours (e.g., 16 hours ahead)",
    )
    final_weight = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Eindgewicht per stuk in gram (gewicht na bakken). Wordt een afgeleid getal van "
            "batch_g (ADR-0028); niet meer los invoeren."
        ),
    )
    batch_g = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text=(
            "De batch van dit recept in gram, zoals de bakker hem typte (ADR-0028). Wordt tot "
            "R5 niet gelezen bij het rekenen."
        ),
    )
    production_loss = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Override productieverlies %. Leeg = tenant default.",
    )
    bake_loss = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Override bakverlies %. Leeg = tenant default.",
    )
    default_quantity = models.PositiveIntegerField(
        default=1,
        help_text="Default batch-grootte voor productie (aantal stuks)",
    )
    batch_invoer = models.BooleanField(
        default=False,
        help_text=(
            "Recept wordt per batch ingevoerd: de getypte grammen zijn 1 batch, "
            "final_weight is afgeleid (batch-grammen / verliesfactor / default_quantity) "
            "en geen invoer."
        ),
    )
    rekenwijze = models.CharField(
        max_length=4,
        choices=Rekenwijze.RECEPT_CHOICES,
        blank=True,
        default=Rekenwijze.ONBEPAALD,
        help_text=(
            "Hoe dit deeg rekent (ADR-0027): elke regel een percentage van het meel, of elke "
            "regel een gewicht naar verhouding. Leeg = de rekenmotor leidt het af. Alleen de "
            "server zet dit veld."
        ),
    )
    notes = models.TextField(blank=True)
    input_mode = models.CharField(
        max_length=4,
        choices=InputMode.CHOICES,
        default=InputMode.GRAM,
        help_text="Whether ingredients are entered as grams or baker's percentages",
    )
    is_active = models.BooleanField(default=True)
    houd_voorraad = models.BooleanField(
        default=False,
        help_text="Opt-in: houd de geschatte voorraad van dit maak-artikel bij.",
    )
    uitgang = models.CharField(
        max_length=10,
        choices=Uitgang.CHOICES,
        default=Uitgang.DEFAULT,
        help_text="Hoe het recept de voorraad verlaat: verkoop (per stuk) of verbruik (per gram).",
    )
    voorraad_eenheid = models.CharField(
        max_length=10,
        choices=VoorraadEenheid.CHOICES,
        default=VoorraadEenheid.DEFAULT,
        help_text="Eenheid waarin de voorraad wordt geteld. Verbruik impliceert gram.",
    )
    # In welke eenheid de bakker de gewichten typt (productowner 6 dec 2026, "1c"):
    # {"standaard": "g"|"kg", "regels": {"<ingrediëntnaam>": "g"|"kg"}}. Leeg = automatisch
    # (vanaf 1000 g in kg). Een manier van typen, geen receptwijziging: buiten de receptversies.
    eenheden = models.JSONField(
        default=dict,
        db_default=models.Value({}, output_field=models.JSONField()),
        blank=True,
        help_text="Invoereenheid g/kg voor het recept en per regel (alleen weergave).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("tenant", "name")]
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        """Fail-closed vangnet: verbruik-uitgang telt altijd in gram.

        De Form/service-laag leidt de eenheid af (buitendeur); dit model
        weigert een tegenstrijdige combinatie voor callers die de voordeur
        overslaan (verbruik + stuks), i.p.v. die stil te corrigeren.
        """
        super().clean()
        if self.uitgang == Uitgang.VERBRUIK and self.voorraad_eenheid == VoorraadEenheid.STUKS:
            raise ValidationError(
                {"voorraad_eenheid": "Een verbruik-artikel wordt in gram geteld, niet in stuks."}
            )


class RecipeIngredient(models.Model):
    """
    An ingredient within a recipe.
    percentage is altijd gevuld, amount_grams optioneel (originele invoer bij gram-mode).
    Directly linked to Recipe (flat model, no intermediate block).
    """

    recipe = models.ForeignKey(
        Recipe,
        on_delete=models.CASCADE,
        related_name="recipe_ingredients",
    )
    ingredient = models.ForeignKey(
        Ingredient,
        on_delete=models.PROTECT,
        related_name="recipe_usages",
    )
    # 7 decimalen: een gram getypt bij N keer het recept komt in een procentdeeg als percentage
    # van het meel; op 4 decimalen ligt hij in een groot deeg tot N x 0,03 g naast (VOOR_PO 15).
    percentage = models.DecimalField(
        max_digits=12,
        decimal_places=7,
        null=True,
        blank=True,
        help_text="Baker's percentage",
    )
    # Op 0,0001 g (productowner 9 dec, VOOR_PO 15): getypt bij N keer het recept deelt door N en dat
    # moet bij N keer weer het getypte geven; de motor rondt per regel af na het schalen.
    amount_grams = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Fixed amount in grams",
    )
    input_mode = models.CharField(
        max_length=10,
        choices=InputMode.CHOICES,
        default=InputMode.DEFAULT,
    )
    is_flour = models.BooleanField(
        default=False,
        help_text="Whether this counts as flour for baker's percentage (100% reference)",
    )
    is_weekwater = models.BooleanField(
        default=False,
        help_text=(
            "Weekwater/soaker-water: telt niet mee voor de werkende hydratatie. "
            "De bakker markeert dit zelf (geen auto-detectie)."
        ),
    )
    display_order = models.IntegerField(default=0)

    class Meta:
        indexes = [
            models.Index(fields=["recipe", "display_order"]),
        ]
        ordering = ["display_order"]

    def __str__(self) -> str:
        return f"{self.recipe.name} - {self.ingredient.name}"


class RecipeComposition(models.Model):
    """
    Links a parent recipe to a child recipe (component).
    Each component is itself a standalone recipe.
    """

    parent_recipe = models.ForeignKey(
        Recipe,
        on_delete=models.CASCADE,
        related_name="components",
    )
    child_recipe = models.ForeignKey(
        Recipe,
        on_delete=models.PROTECT,
        related_name="used_in",
    )
    role = models.CharField(
        max_length=20,
        choices=ComponentRole.CHOICES,
        default=ComponentRole.DEFAULT,
    )
    is_main_dough_ingredient = models.BooleanField(
        default=False,
        help_text="Als True: dit recept verschijnt ook als ingrediënt-regel in het hoofddeeg op de bereidingskaart.",
    )
    amount_grams = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Totaalgewicht van dit component in gram (voor schaling)",
    )
    percentage = models.DecimalField(
        max_digits=12,
        decimal_places=7,
        null=True,
        blank=True,
        help_text="Component percentage of parent flour basis (pct-mode recipes)",
    )
    display_order = models.IntegerField(default=0)

    rekenwijze = models.CharField(
        max_length=4,
        choices=Rekenwijze.KOPPEL_CHOICES,
        blank=True,
        default=Rekenwijze.ONBEPAALD,
        help_text=(
            "Hoe deze koppeling rekent (ADR-0027): percentage van het meel van het recept "
            "erboven, gewicht naar verhouding, of de rest van de batch (basisdeeg). Leeg = "
            "de rekenmotor leidt het af. Alleen de server zet dit veld."
        ),
    )

    class Meta:
        indexes = [
            models.Index(fields=["parent_recipe", "display_order"]),
        ]
        unique_together = [("parent_recipe", "child_recipe")]
        ordering = ["display_order"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(rekenwijze="")
                    | models.Q(rekenwijze="pct", percentage__isnull=False)
                    | models.Q(rekenwijze="gram", amount_grams__isnull=False)
                    | models.Q(
                        rekenwijze="rest",
                        role="basisdeeg",
                        percentage__isnull=True,
                        amount_grams__isnull=True,
                    )
                ),
                name="koppel_rekenwijze_past_bij_velden",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.parent_recipe.name} <- {self.child_recipe.name}"


class PreparationStep(models.Model):
    """
    Een bereidingsstap binnen een recept.
    Genummerd op display_order. Optioneel met tijd en temperatuur.
    """

    recipe = models.ForeignKey(
        Recipe,
        on_delete=models.CASCADE,
        related_name="preparation_steps",
    )
    instruction = models.TextField(
        help_text="Beschrijving van de stap, bijv. 'Meng droge ingrediënten'",
    )
    duration_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Bereidingstijd in minuten",
    )
    temperature = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Temperatuur in graden Celsius",
    )
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order"]
        indexes = [
            models.Index(fields=["recipe", "display_order"]),
        ]

    def __str__(self) -> str:
        return f"{self.recipe.name} - stap {self.display_order + 1}"


class IngredientChangeLog(models.Model):
    """Audit trail for ingredient changes."""

    ACTION_CHOICES = [
        ("created", "Aangemaakt"),
        ("updated", "Bijgewerkt"),
        ("archived", "Gearchiveerd"),
        ("restored", "Hersteld"),
    ]

    ingredient = models.ForeignKey(
        Ingredient,
        on_delete=models.CASCADE,
        related_name="changelog",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=50, choices=ACTION_CHOICES)
    changes = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.ingredient.name} - {self.action} - {self.created_at}"
