"""Datamigratie: voeg ``webshop_order`` toe aan Product en seed eenmalig.

Forward: voeg het veld toe (additief, default 0) en ken per tenant een
oplopend volgnummer toe aan de top-level producten, gesorteerd op naam. Zo
zijn de waarden distinct (voorwaarde voor latere slot-herverdeling) zonder dat
er iets zichtbaar verandert in de webshop (die sorteerde al op naam).

Reverse: noop. Het veld verdwijnt bij het terugdraaien van de AddField; de
seed-waarden hoeven niet apart hersteld te worden.
"""

from __future__ import annotations

from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor


def seed_webshop_order(apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None) -> None:
    """Ken per tenant een oplopend ``webshop_order`` toe aan top-level producten.

    Idempotent: sorteert deterministisch op ``(name, pk)`` en schrijft alleen
    rijen waarvan de waarde nog niet klopt. Varianten (``parent`` gezet) blijven
    op 0. Een tenant zonder top-level producten levert geen schrijfactie op.
    """
    Product = apps.get_model("products", "Product")

    tenant_ids = (
        Product.objects.filter(parent__isnull=True).values_list("tenant_id", flat=True).distinct()
    )
    for tenant_id in tenant_ids:
        products = list(
            Product.objects.filter(tenant_id=tenant_id, parent__isnull=True).order_by("name", "pk")
        )
        to_update = []
        for index, product in enumerate(products):
            if product.webshop_order != index:
                product.webshop_order = index
                to_update.append(product)
        if to_update:
            Product.objects.bulk_update(to_update, ["webshop_order"])


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0050_merge_20260526_2043"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="webshop_order",
            field=models.PositiveIntegerField(
                db_index=True,
                default=0,
                help_text="Globale volgorde in de webshop (lager = eerder). Ingesteld via sleep-paneel.",
            ),
        ),
        migrations.RunPython(seed_webshop_order, migrations.RunPython.noop),
    ]
