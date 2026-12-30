"""Backfill: afgeleide percentages voor bestaande pct/gram-mix-recepten.

Recepten in de gemengde staat - een recept in pct-modus (root-ingredienten/
onderdelen mét percentages) waarin daarnaast een onderdeel of ingredient ALLEEN
in grammen is opgeslagen (percentage None) - lieten de engine dat gram-only item
rauw meetellen (onderdeel) of stil overslaan (ingredient). C1 dicht dit voor
nieuwe opslag; deze eenmalige backfill geeft bestaande recepten mét een
bloem-basis hetzelfde afgeleide percentage.

Nauw gescoped + fail-closed:
- alleen recepten in pct-modus (som van eigen ingredient- en onderdeel-
  percentages > 0) worden geraakt; een puur-gram recept (gram-proportioneel,
  niet buggy) blijft ongemoeid;
- zonder bloem-basis (geen is_flour-ingredient met grammen) wordt niets geraden -
  de engine signaleert die staat later zichtbaar (C3);
- idempotent: een item dat al een percentage heeft, blijft ongemoeid.

Gebruikt dezelfde afleiding als C1 (`apply_derived_percentages`), als bevroren kopie
hieronder (8 dec 2026, plan één rekenweg COMMIT_R3): de live functie verdwijnt in R6.

Reversible: no-op. Een afgeleid percentage terugdraaien zou de data juist weer in
de inconsistente mix-staat brengen; geen schema-wijziging om te reversen.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations


# Bevroren kopie van recipes.services.recipe_components_normalize.apply_derived_percentages
# (8 dec 2026, plan één rekenweg COMMIT_R3): zelfde quantize, zelfde fail-closed zonder
# bloembasis. Niet meebewegen met latere wijzigingen.
def apply_derived_percentages(items, flour_grams):
    needs_derive = [it for it in items if it.percentage is None and it.amount_grams is not None]
    if not needs_derive or not flour_grams or flour_grams <= 0:
        return
    for it in needs_derive:
        it.percentage = (it.amount_grams / flour_grams * Decimal("100")).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )


def backfill_component_pct(apps, schema_editor):
    """Geef gram-only onderdelen/ingredienten in pct-recepten met bloem-basis
    een afgeleid percentage (zelfde afleiding als de C1 save-laag)."""
    Recipe = apps.get_model("recipes", "Recipe")

    updated_recipes = 0
    updated_rows = 0
    skipped_no_flour = 0

    recipes = Recipe.objects.prefetch_related("recipe_ingredients", "components")
    for recipe in recipes:
        ingredients = list(recipe.recipe_ingredients.all())
        components = list(recipe.components.all())

        gram_only = [
            r
            for r in (*ingredients, *components)
            if r.percentage is None and r.amount_grams is not None
        ]
        if not gram_only:
            continue

        # pct-modus? Anders is het een (niet-buggy) puur-gram recept -> ongemoeid.
        total_pct = sum(
            (r.percentage for r in (*ingredients, *components) if r.percentage is not None),
            Decimal("0"),
        )
        if total_pct <= 0:
            continue

        flour_grams = sum(
            (ri.amount_grams for ri in ingredients if ri.is_flour and ri.amount_grams is not None),
            Decimal("0"),
        )
        if flour_grams <= 0:
            # fail-closed: geen bloem-basis -> niet raden (zichtbaar voor de engine, C3)
            skipped_no_flour += 1
            continue

        # Zelfde afleiding als C1 (single source). Muteert percentage in-place.
        apply_derived_percentages(ingredients, flour_grams)
        apply_derived_percentages(components, flour_grams)

        touched = 0
        for item in gram_only:
            if item.percentage is None:
                continue  # zou niet voorkomen bij flour_grams>0, maar fail-closed
            item.save(update_fields=["percentage"])
            touched += 1
        if touched:
            updated_rows += touched
            updated_recipes += 1

    if updated_rows or skipped_no_flour:
        print(
            f"  Backfill pct/gram-mix: {updated_rows} regels in {updated_recipes} recepten "
            f"({skipped_no_flour} recepten overgeslagen zonder bloem-basis)"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0030_ingredient_gewicht_per_stuk_g"),
    ]

    operations = [
        migrations.RunPython(backfill_component_pct, migrations.RunPython.noop),
    ]
