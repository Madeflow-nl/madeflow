"""Populate tenant FK on existing PickupLocation rows (assign to Tenant pk=1)."""

from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    PickupLocation = apps.get_model("orders", "PickupLocation")
    Tenant = apps.get_model("core", "Tenant")
    tenant = Tenant.objects.filter(pk=1).first()
    if tenant:
        PickupLocation.objects.filter(tenant__isnull=True).update(tenant=tenant)


def backwards(apps, schema_editor):
    PickupLocation = apps.get_model("orders", "PickupLocation")
    PickupLocation.objects.all().update(tenant=None)


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0016_pickuplocation_tenant_nullable"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
