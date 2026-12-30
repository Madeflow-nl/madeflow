"""De kuip bij per stuk verdwijnt (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c, stap 9 deel 2).

Fail-closed (besluit sessie-manager 5 dec 2026, 2a): heeft nog één recept een batchgewicht, dan
weigert de migratie en noemt ze de recepten. Geen opgeslagen getal verdwijnt stil; de bakker of
de beheerder zet zo'n recept eerst zelf om (per batch, of het batchgewicht leeg). Gemeten 5 dec
2026: 0 op customers, canary (161 recepten) en demo (310).
"""

from django.db import migrations


def weiger_als_gevuld(apps, schema_editor):  # type: ignore[no-untyped-def]
    Recipe = apps.get_model("recipes", "Recipe")
    gevuld = list(
        Recipe.objects.filter(batch_gewicht__isnull=False)
        .order_by("tenant_id", "id")
        .values_list("tenant_id", "id", "name", "batch_gewicht")[:50]
    )
    if gevuld:
        regels = "\n".join(f"  tenant {t} recept {i} {n!r}: {g} g" for t, i, n, g in gevuld)
        raise RuntimeError(
            "Migratie recipes 0045 geweigerd: deze recepten hebben nog een batchgewicht "
            f"(eerste 50):\n{regels}\nZet ze eerst om; er wordt niets stil weggegooid."
        )


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0044_rekenwijze_vullen"),
    ]

    operations = [
        migrations.RunPython(weiger_als_gevuld, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name="recipe",
            name="recept_per_batch_zonder_batchgewicht",
        ),
        migrations.RemoveField(
            model_name="recipe",
            name="batch_gewicht",
        ),
    ]
