"""Bestaande tenants starten met een niet-geverifieerd eigen domein.

Vervangt een eerdere migratie met een organisatiegebonden naam. Alle bestaande databases hebben
deze naam vastgelegd (15 nov 2026), dus de verwijzing naar de oude naam is weg.
Op een verse database bestaat alleen de standaard-tenant.
"""

from typing import Any

from django.db import migrations


def domein_niet_geverifieerd(apps: Any, schema_editor: Any) -> None:
    # tenant-unscoped: datamigratie over alle tenants, geen klantinput.
    apps.get_model("core", "Tenant").objects.update(domain_verified=False)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0041_add_domain_verified"),
    ]

    operations = [
        migrations.RunPython(domein_niet_geverifieerd, migrations.RunPython.noop),
    ]
