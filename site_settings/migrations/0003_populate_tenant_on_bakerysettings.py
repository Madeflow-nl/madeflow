"""Data migration: link existing BakerySettings to tenant and create for others."""

from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    BakerySettings = apps.get_model("site_settings", "BakerySettings")

    # Link orphan records to the first tenant (the original singleton)
    first_tenant = Tenant.objects.order_by("pk").first()
    if first_tenant:
        BakerySettings.objects.filter(tenant__isnull=True).update(tenant_id=first_tenant.pk)

    # Delete any remaining orphans (no tenants exist at all)
    BakerySettings.objects.filter(tenant__isnull=True).delete()

    # Create a BakerySettings for every tenant that doesn't have one yet
    for tenant in Tenant.objects.all():
        BakerySettings.objects.get_or_create(
            tenant=tenant,
            defaults={
                "bakery_name": tenant.name or "Bakkerij Naam",
                "address_line1": "",
                "postcode": "",
                "city": "",
                "country": "NL",
            },
        )


def backwards(apps, schema_editor):
    BakerySettings = apps.get_model("site_settings", "BakerySettings")
    BakerySettings.objects.all().update(tenant=None)


class Migration(migrations.Migration):
    dependencies = [
        ("site_settings", "0002_add_nullable_tenant_to_bakerysettings"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
