"""Sync open_days from opening_schedule for all existing PickupLocations."""

from django.db import migrations


def sync_open_days(apps, schema_editor):
    PickupLocation = apps.get_model("orders", "PickupLocation")
    updated = 0
    for loc in PickupLocation.objects.filter(opening_schedule__isnull=False).exclude(
        opening_schedule={}
    ):
        open_days = [int(k) for k, v in loc.opening_schedule.items() if v.get("open")]
        if sorted(loc.open_days or []) != sorted(open_days):
            loc.open_days = open_days
            loc.save(update_fields=["open_days"])
            updated += 1


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0039_bump_onboarding_step_for_reviews"),
    ]

    operations = [
        migrations.RunPython(sync_open_days, noop),
    ]
