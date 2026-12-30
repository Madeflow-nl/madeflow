"""Data migration: create the default Tenant singleton."""

from __future__ import annotations

from django.db import migrations


def create_default_tenant(apps, schema_editor):
    """Create the default tenant if it doesn't exist."""
    Tenant = apps.get_model("core", "Tenant")
    Tenant.objects.get_or_create(
        slug="default",
        defaults={
            "name": "Default",
            "order_prefix": "BLU",
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_default_tenant, migrations.RunPython.noop),
    ]
