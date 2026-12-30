"""
Data migration: mark all existing tenants as onboarding-completed.

Migration 0033 added onboarding_completed with default=False, which would
redirect existing tenants into the wizard. This migration fixes that by
setting onboarding_completed=True for all tenants that exist at migration time.
"""

from __future__ import annotations

from django.db import migrations


def set_existing_tenants_onboarded(apps, schema_editor):  # type: ignore[no-untyped-def]
    Tenant = apps.get_model("core", "Tenant")
    Tenant.objects.all().update(onboarding_completed=True)


def reverse_onboarded(apps, schema_editor):  # type: ignore[no-untyped-def]
    Tenant = apps.get_model("core", "Tenant")
    Tenant.objects.all().update(onboarding_completed=False)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0033_tenant_onboarding_fields"),
    ]

    operations = [
        migrations.RunPython(set_existing_tenants_onboarded, reverse_onboarded),
    ]
