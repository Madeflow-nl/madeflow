"""Datamigratie: elke bestaande optie komt in een lijst "Opties" (ADR-0025 Regel 6).

Forward: per product met opties één ``Keuzelijst`` "Opties" (tenant van het product) en één
``ProductKeuzelijst`` (min 0, max = aantal opties, geen herhaling, op de klantbon). De opties
houden hun id; alleen ``lijst`` wordt gezet. Varianten erven de lijst via het hoofdproduct
(dat regelt de centrale bron), dus er komt alleen een lijst bij het product waar de opties hangen.

Reverse: ``lijst`` weer leeg en de lijsten "Opties" (met hun koppelingen) weg.

Querybudget: één leesquery voor de opties, per product met opties twee INSERTs en één UPDATE.
"""

from __future__ import annotations

from collections import defaultdict

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

NAAM = "Opties"


def opties_naar_lijst(apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None) -> None:
    ProductOption = apps.get_model("products", "ProductOption")
    Keuzelijst = apps.get_model("products", "Keuzelijst")
    ProductKeuzelijst = apps.get_model("products", "ProductKeuzelijst")

    per_product: dict[tuple[int, int], list[int]] = defaultdict(list)
    for pk, product_id, tenant_id in (
        ProductOption.objects.filter(lijst__isnull=True)
        .order_by("product_id", "pk")
        .values_list("pk", "product_id", "product__tenant_id")
    ):
        per_product[(product_id, tenant_id)].append(pk)

    for (product_id, tenant_id), ids in per_product.items():
        lijst = Keuzelijst.objects.create(tenant_id=tenant_id, naam=NAAM)
        ProductKeuzelijst.objects.create(
            tenant_id=tenant_id,
            product_id=product_id,
            lijst=lijst,
            min=0,
            max=len(ids),
            herhaling_mag=False,
            op_klantbon=True,
        )
        ProductOption.objects.filter(pk__in=ids).update(lijst=lijst)


def lijst_terug(apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None) -> None:
    ProductOption = apps.get_model("products", "ProductOption")
    Keuzelijst = apps.get_model("products", "Keuzelijst")
    ProductOption.objects.update(lijst=None)
    Keuzelijst.objects.filter(naam=NAAM).delete()


class Migration(migrations.Migration):

    dependencies = [("products", "0090_keuzelijst")]

    operations = [migrations.RunPython(opties_naar_lijst, lijst_terug)]
