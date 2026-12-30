"""Populate Product.tenant from the single existing Tenant."""

from django.db import migrations


def forwards(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    Product = apps.get_model("products", "Product")
    tenant = Tenant.objects.first()
    if tenant:
        Product.objects.filter(tenant__isnull=True).update(tenant=tenant)


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0012_product_tenant_nullable"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
