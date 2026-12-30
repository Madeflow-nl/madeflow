"""Populate tenant FK on existing Order rows (assign to Tenant pk=1)."""

from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    Tenant = apps.get_model("core", "Tenant")
    tenant = Tenant.objects.filter(pk=1).first()
    if tenant:
        Order.objects.filter(tenant__isnull=True).update(tenant=tenant)


def backwards(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    Order.objects.all().update(tenant=None)


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0019_order_tenant_nullable"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
