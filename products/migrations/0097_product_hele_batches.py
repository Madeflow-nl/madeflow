# COMMIT_R14a: hele batches als vastgelegde keuze per product. Additief: een kolom met
# kolomstandaard (oude code die een product aanmaakt blijft werken, zie 0096) en een vulling met
# de uitkomst van de regel van nu op de gekoppelde producten, zoals het receptscherm hem toonde.

from typing import Any

from django.db import migrations, models


def regel_van_nu(per_batch: bool, stuks_per_batch: Any, is_variant: bool, andere: int) -> bool:
    """Bevroren kopie van ``plant_hele_batches`` van vóór R14a met de telling van het scherm.

    *andere*: hoeveel andere actieve producten aan hetzelfde recept hangen (``gekoppelde_producten``
    zonder het product zelf).
    """
    if not per_batch:
        return False
    if stuks_per_batch is not None:
        return True
    return not is_variant and andere == 0


def vul_hele_batches(apps: Any, schema_editor: Any) -> None:
    Product = apps.get_model("products", "Product")
    Recipe = apps.get_model("recipes", "Recipe")
    per_batch = set(Recipe.objects.filter(batch_invoer=True).values_list("pk", flat=True))
    if not per_batch:
        return
    rijen = list(
        Product.objects.values(
            "pk", "recipe_id", "parent_id", "is_active", "stuks_per_batch", "parent__recipe_id"
        )
    )
    actief = {r["pk"] for r in rijen if r["is_active"]}

    def recept(r: dict[str, Any]) -> Any:
        if r["recipe_id"] is not None:
            return r["recipe_id"]
        if r["parent_id"] is not None:
            return r["parent__recipe_id"]
        return None

    # Gekoppeld zoals het scherm: actief, met het recept zelf of als variant zonder eigen recept
    # van een actieve ouder met het recept.
    gekoppeld: dict[Any, set[int]] = {}
    for r in rijen:
        rid = recept(r)
        if rid is None or r["pk"] not in actief:
            continue
        if r["recipe_id"] is None and r["parent_id"] not in actief:
            continue
        gekoppeld.setdefault(rid, set()).add(r["pk"])

    aan = []
    for r in rijen:
        rid = recept(r)
        if rid not in per_batch:
            continue
        is_variant = r["parent_id"] is not None or r["recipe_id"] != rid
        andere = len(gekoppeld.get(rid, set()) - {r["pk"]})
        if regel_van_nu(True, r["stuks_per_batch"], is_variant, andere):
            aan.append(r["pk"])
    Product.objects.filter(pk__in=aan).update(hele_batches=True)


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0096_enkelvoudige_cadeaubon_db_default"),
        ("recipes", "0051_batch_g_vullen"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="hele_batches",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Rekent in hele batches van het recept (vastgelegd bij koppelen of per batch zetten).",
            ),
        ),
        migrations.RunPython(vul_hele_batches, migrations.RunPython.noop),
    ]
