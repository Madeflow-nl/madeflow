"""Data migration: populate VatCategory.tenant and consolidate to 3 categories."""

from __future__ import annotations

from decimal import Decimal

from django.db import migrations


def populate_vatcategory_tenant(apps, schema_editor):
    """
    Per VatCategory with tenant=NULL:
    - Find which tenants reference it via products
    - 0 tenants: assign to first tenant (fallback)
    - 1 tenant: assign directly
    - >1 tenants: original gets first tenant, duplicate for each additional
      tenant with temporary slug '{slug}-{tenant_id}' (global unique still active)

    Then consolidate: reassign products from Voedsel→Laag, Overig→Hoog per tenant.
    Delete orphaned Voedsel/Overig categories.
    Finally: create 'Vrijgesteld' (0%) for each tenant that doesn't have one.
    """
    VatCategory = apps.get_model("products", "VatCategory")
    Product = apps.get_model("products", "Product")
    Tenant = apps.get_model("core", "Tenant")

    all_tenants = list(Tenant.objects.all())
    if not all_tenants:
        return

    # --- Step 1: Assign tenant to all VatCategories ---
    for vc in VatCategory.objects.filter(tenant__isnull=True):
        tenant_ids = list(
            Product.objects.filter(vat_category=vc).values_list("tenant_id", flat=True).distinct()
        )

        if not tenant_ids:
            vc.tenant_id = all_tenants[0].pk
            vc.save(update_fields=["tenant_id"])
            continue

        # First tenant gets the original
        vc.tenant_id = tenant_ids[0]
        vc.save(update_fields=["tenant_id"])

        # Additional tenants get a duplicate with temporary slug
        for tid in tenant_ids[1:]:
            new_vc = VatCategory.objects.create(
                tenant_id=tid,
                name=vc.name,
                slug=f"{vc.slug}-{tid}",
                rate=vc.rate,
            )
            Product.objects.filter(tenant_id=tid, vat_category=vc).update(vat_category=new_vc)

    # --- Step 2: Consolidate Voedsel→Laag, Overig→Hoog per tenant ---
    consolidation_map = {
        "voedsel": "laag",
        "overig": "hoog",
    }

    for old_slug_base, target_slug_base in consolidation_map.items():
        # Find all VatCategories matching the old slug (including tenant suffixed ones)
        old_vcs = VatCategory.objects.filter(slug__startswith=old_slug_base)
        for old_vc in old_vcs:
            tid = old_vc.tenant_id
            # Find the target VatCategory for this tenant
            target_vc = VatCategory.objects.filter(
                tenant_id=tid, slug__startswith=target_slug_base
            ).first()
            if target_vc:
                Product.objects.filter(vat_category=old_vc).update(vat_category=target_vc)
                old_vc.delete()

    # --- Step 3: Create 'Vrijgesteld' (0%) per tenant ---
    for tenant in all_tenants:
        existing_slugs = list(
            VatCategory.objects.filter(tenant_id=tenant.pk).values_list("slug", flat=True)
        )
        # Check for vrijgesteld with or without tenant suffix
        has_vrijgesteld = any(s.startswith("vrijgesteld") for s in existing_slugs)
        if not has_vrijgesteld:
            # Use tenant-suffixed slug if 'vrijgesteld' already taken globally
            slug = "vrijgesteld"
            if VatCategory.objects.filter(slug=slug).exists():
                slug = f"vrijgesteld-{tenant.pk}"
            VatCategory.objects.create(
                tenant_id=tenant.pk,
                name="Vrijgesteld",
                slug=slug,
                rate=Decimal("0.0000"),
            )


def drop_slug_unique_constraint(apps, schema_editor):
    """Drop the global unique constraint on slug — only needed on PostgreSQL.

    SQLite doesn't support ALTER TABLE DROP CONSTRAINT and never had this
    constraint in the first place (it was created by Django's AddField which
    uses a CREATE TABLE on SQLite).
    """
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "ALTER TABLE products_vatcategory DROP CONSTRAINT IF EXISTS products_vatcategory_slug_key;"
    )


def reverse_noop(apps, schema_editor):
    """Reverse is a no-op; data cannot be un-consolidated."""


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0030_add_featured_product_count_to_tenant"),
        ("products", "0022_vatcategory_tenant_nullable"),
    ]

    operations = [
        migrations.RunPython(
            drop_slug_unique_constraint,
            reverse_noop,
        ),
        migrations.RunPython(
            populate_vatcategory_tenant,
            reverse_noop,
            elidable=True,
        ),
    ]
