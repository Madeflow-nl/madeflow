"""Vult de slug van bestaande hoofdproducten (docs/features/winkelpaginas.md).

De logica staat hier bewust los van ``products.services.slug``: een migratie mag niet
meeveranderen met app-code. Zelfde regels: slug uit de naam, uniek per tenant, botsing
krijgt een volgnummer, varianten krijgen geen slug. Terugdraaien zet alles weer op leeg.
"""

from __future__ import annotations

from django.db import migrations
from django.utils.text import slugify

SLUG_MAX = 200


def vul_slugs(apps, schema_editor):  # type: ignore[no-untyped-def]
    Product = apps.get_model("products", "Product")
    bezet: dict[int, set[str]] = {}
    for tenant_id, slug in Product.objects.exclude(slug__isnull=True).values_list(
        "tenant_id", "slug"
    ):
        bezet.setdefault(tenant_id, set()).add(slug)
    te_vullen = Product.objects.filter(slug__isnull=True, parent__isnull=True).order_by(
        "tenant_id", "id"
    )
    for product in te_vullen.only("id", "tenant_id", "name").iterator():
        basis = slugify(product.name or "")[:SLUG_MAX].strip("-") or "product"
        tenant_bezet = bezet.setdefault(product.tenant_id, set())
        kandidaat = basis
        nummer = 2
        while kandidaat in tenant_bezet:
            kandidaat = f"{basis}-{nummer}"
            nummer += 1
        tenant_bezet.add(kandidaat)
        Product.objects.filter(pk=product.pk).update(slug=kandidaat)


def leeg_slugs(apps, schema_editor):  # type: ignore[no-untyped-def]
    Product = apps.get_model("products", "Product")
    Product.objects.update(slug=None, slug_vastgezet_op=None)


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0076_product_slug"),
    ]

    operations = [
        migrations.RunPython(vul_slugs, leeg_slugs),
    ]
