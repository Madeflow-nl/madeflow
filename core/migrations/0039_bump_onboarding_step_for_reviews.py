"""Bump onboarding_step for tenants past the business step.

A new 'reviews' step is inserted at position 3, shifting all
subsequent steps +1. Only affects tenants still in onboarding.
"""

from django.db import migrations, models


def bump_step(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    Tenant.objects.filter(
        onboarding_completed=False,
        onboarding_step__gte=3,
    ).update(onboarding_step=models.F("onboarding_step") + 1)


def unbump_step(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    Tenant.objects.filter(
        onboarding_completed=False,
        onboarding_step__gte=4,
    ).update(onboarding_step=models.F("onboarding_step") - 1)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0038_tenant_slug_validator"),
    ]

    operations = [
        migrations.RunPython(bump_step, unbump_step),
    ]
