"""Data migration: link existing MaintenanceState to tenant and create for others."""

from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    MaintenanceState = apps.get_model("core", "MaintenanceState")

    # Link orphan records to the first tenant (the original singleton)
    first_tenant = Tenant.objects.order_by("pk").first()
    if first_tenant:
        MaintenanceState.objects.filter(tenant__isnull=True).update(tenant_id=first_tenant.pk)

    # Delete any remaining orphans (no tenants exist at all)
    MaintenanceState.objects.filter(tenant__isnull=True).delete()

    # Create a MaintenanceState for every tenant that doesn't have one yet
    for tenant in Tenant.objects.all():
        MaintenanceState.objects.get_or_create(
            tenant=tenant,
            defaults={"write_locked": False},
        )


def backwards(apps, schema_editor):
    MaintenanceState = apps.get_model("core", "MaintenanceState")
    MaintenanceState.objects.all().update(tenant=None)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0023_add_nullable_tenant_to_maintenancestate"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
