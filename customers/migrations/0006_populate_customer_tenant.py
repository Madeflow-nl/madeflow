"""Populate tenant FK on existing Customer rows (assign to Tenant pk=1)."""

from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    Customer = apps.get_model("customers", "Customer")
    Tenant = apps.get_model("core", "Tenant")
    tenant = Tenant.objects.filter(pk=1).first()
    if tenant:
        Customer.objects.filter(tenant__isnull=True).update(tenant=tenant)


def backwards(apps, schema_editor):
    Customer = apps.get_model("customers", "Customer")
    Customer.objects.all().update(tenant=None)


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0005_customer_tenant_nullable"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
