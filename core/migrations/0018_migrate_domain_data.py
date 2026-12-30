"""Data migration: strip 'bestellen.' prefix and set hosting_mode."""

from __future__ import annotations

from django.db import migrations


def migrate_domain_data(apps, schema_editor):
    """Strip 'bestellen.' prefix from domain and set hosting_mode to 'module'."""
    Tenant = apps.get_model("core", "Tenant")
    for tenant in Tenant.objects.all():
        if tenant.domain.startswith("bestellen."):
            tenant.domain = tenant.domain.removeprefix("bestellen.")
            tenant.hosting_mode = "module"
            tenant.save(update_fields=["domain", "hosting_mode"])


def reverse_domain_data(apps, schema_editor):
    """Reverse: prepend 'bestellen.' to domain for module tenants."""
    Tenant = apps.get_model("core", "Tenant")
    for tenant in Tenant.objects.filter(hosting_mode="module"):
        tenant.domain = f"bestellen.{tenant.domain}"
        tenant.hosting_mode = "full"
        tenant.save(update_fields=["domain", "hosting_mode"])


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0017_add_hosting_mode"),
    ]

    operations = [
        migrations.RunPython(migrate_domain_data, reverse_domain_data),
    ]
