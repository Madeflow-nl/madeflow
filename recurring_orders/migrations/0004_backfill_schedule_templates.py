"""COMMIT_5: AddField + data-backfill van ScheduleTemplate vanuit OrderSchedule.

Eerst veld `legacy_schedule_id` (nullable + indexed) op ScheduleTemplate.
Daarna RunPython die de helper `_backfill_schedule_templates.run` aanroept.
Idempotent: tweede run skipt records met bekend legacy-id.

Backwards verwijdert alleen records met `legacy_schedule_id IS NOT NULL` zodat
handmatig aangemaakte templates ongemoeid blijven.
"""

from __future__ import annotations

from django.db import migrations, models


def _forwards(apps, schema_editor):  # type: ignore[no-untyped-def]
    from recurring_orders._backfill_schedule_templates import run

    run(apps)


def _backwards(apps, schema_editor):  # type: ignore[no-untyped-def]
    from recurring_orders._backfill_schedule_templates import reverse

    reverse(apps)


class Migration(migrations.Migration):
    dependencies = [
        ("recurring_orders", "0003_scheduletemplate_scheduletemplateline_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="scheduletemplate",
            name="legacy_schedule_id",
            field=models.PositiveIntegerField(
                blank=True,
                help_text=(
                    "Tijdelijk spoor naar de OrderSchedule.id van waaruit deze "
                    "template via data-migratie is aangemaakt. Mag in latere "
                    "commits weg."
                ),
                null=True,
            ),
        ),
        migrations.RunPython(_forwards, _backwards),
    ]
