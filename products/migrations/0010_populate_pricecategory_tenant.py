"""Populate tenant FK on existing PriceCategory rows (assign to Tenant pk=1)."""

from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    PriceCategory = apps.get_model("products", "PriceCategory")
    Tenant = apps.get_model("core", "Tenant")
    tenant = Tenant.objects.filter(pk=1).first()
    if tenant:
        PriceCategory.objects.filter(tenant__isnull=True).update(tenant=tenant)


def backwards(apps, schema_editor):
    PriceCategory = apps.get_model("products", "PriceCategory")
    PriceCategory.objects.all().update(tenant=None)


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0009_pricecategory_tenant_nullable"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
