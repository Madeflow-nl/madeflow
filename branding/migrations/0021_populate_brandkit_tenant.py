"""Link existing BrandKit to the default Tenant (pk=1)."""

from __future__ import annotations

from django.db import migrations


def link_brandkit_to_tenant(apps, schema_editor):
    BrandKit = apps.get_model("branding", "BrandKit")
    Tenant = apps.get_model("core", "Tenant")
    tenant = Tenant.objects.first()
    if tenant:
        BrandKit.objects.filter(tenant__isnull=True).update(tenant=tenant)


def unlink_brandkit_from_tenant(apps, schema_editor):
    BrandKit = apps.get_model("branding", "BrandKit")
    BrandKit.objects.all().update(tenant=None)


class Migration(migrations.Migration):

    dependencies = [
        ("branding", "0020_brandkit_tenant"),
    ]

    operations = [
        migrations.RunPython(
            link_brandkit_to_tenant,
            reverse_code=unlink_brandkit_from_tenant,
        ),
    ]
