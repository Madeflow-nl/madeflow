"""Datamigratie: voeg ``ProductCategoryOrder`` toe en seed eenmalig.

Forward: maak de tabel aan (additief) en seed voor elke bestaande koppeling
tussen een top-level product en een categorie één rij met de huidige
``Product.webshop_order`` als startwaarde. Zo verandert er niets zichtbaar: de
per-categorie volgorde begint gelijk aan de Alles-volgorde en wordt pas anders
zodra de bakker een categorie apart sorteert (COMMIT_3).

Reverse: noop. De rijen verdwijnen bij het terugdraaien van ``CreateModel``.

Querybudget: één lees-query voor de producten + één voor de geprefetchte
categorieën + ``ceil(rijen / 1000)`` ``bulk_create``-INSERTs. Constant in het
aantal koppelingen (geen N+1). De seed-test pint dit met ``assertNumQueries``.
"""

from __future__ import annotations

import django.db.models.deletion
from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor


def seed_product_category_order(apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None) -> None:
    """Seed één PCO-rij per (top-level product, categorie)-koppeling.

    Idempotent: ``ignore_conflicts=True`` samen met de ``UniqueConstraint`` op
    ``(product, category)`` zorgt dat een herhaalde run geen duplicaten maakt.
    Varianten (``parent`` gezet) en producten zonder categorieën leveren geen
    rijen op.
    """
    Product = apps.get_model("products", "Product")
    ProductCategoryOrder = apps.get_model("products", "ProductCategoryOrder")

    products = Product.objects.filter(parent__isnull=True).prefetch_related("categories")
    rows = [
        ProductCategoryOrder(
            tenant_id=product.tenant_id,
            product_id=product.id,
            category_id=category.id,
            order=product.webshop_order,
        )
        for product in products
        for category in product.categories.all()
    ]
    if rows:
        ProductCategoryOrder.objects.bulk_create(rows, batch_size=1000, ignore_conflicts=True)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0050_tenant_auto_invoice_on_cod"),
        ("products", "0051_product_webshop_order"),
    ]

    operations = [
        migrations.CreateModel(
            name="ProductCategoryOrder",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "order",
                    models.PositiveIntegerField(
                        help_text="Volgorde binnen deze categorie (lager = eerder)."
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "category",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="product_orders",
                        to="products.productcategory",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="category_orders",
                        to="products.product",
                    ),
                ),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="product_category_orders",
                        to="core.tenant",
                    ),
                ),
            ],
            options={
                "ordering": ["category", "order"],
                "indexes": [
                    models.Index(
                        fields=["category", "order"], name="products_pr_categor_154431_idx"
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("product", "category"), name="uniq_pco_product_category"
                    )
                ],
            },
        ),
        migrations.RunPython(seed_product_category_order, migrations.RunPython.noop),
    ]
