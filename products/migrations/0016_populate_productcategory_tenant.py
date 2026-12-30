"""Populate ProductCategory.tenant from the single existing Tenant."""

from django.db import migrations


def forwards(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    ProductCategory = apps.get_model("products", "ProductCategory")
    tenant = Tenant.objects.first()
    if tenant:
        ProductCategory.objects.filter(tenant__isnull=True).update(tenant=tenant)


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0015_productcategory_tenant_nullable"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
