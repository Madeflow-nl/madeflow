"""COMMIT_6: voeg `OrderSchedule.template` FK toe + index + link bestaande schedules.

Schema-wijziging: nullable FK naar `ScheduleTemplate` op `OrderSchedule`. Wordt
in COMMIT_7 ingezet als primaire read-bron; tot dan blijft `template_order` de
read-source. Dual-write voor nieuwe schedules is geregeld in
`services/create.py::_maybe_dual_write_template` achter de
`RECURRING_TEMPLATE_DUAL_WRITE`-flag.

Data-wijziging: link iedere bestaande `OrderSchedule` aan de `ScheduleTemplate`
die in COMMIT_5 via `legacy_schedule_id` is aangemaakt. Schedules zonder
backfill-template (non-pickup, geen pickup_location) blijven met `template=NULL`
hangen tot fase 4 - die behouden het oude pad.

Idempotent: alleen schedules waar `template_id IS NULL` worden geupdate.
"""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


def _link_existing_schedules(apps, schema_editor):  # type: ignore[no-untyped-def]
    OrderSchedule = apps.get_model("recurring_orders", "OrderSchedule")
    ScheduleTemplate = apps.get_model("recurring_orders", "ScheduleTemplate")

    template_by_legacy_id = dict(
        ScheduleTemplate.objects.filter(legacy_schedule_id__isnull=False).values_list(
            "legacy_schedule_id", "id"
        )
    )
    if not template_by_legacy_id:
        return

    linked = 0
    for schedule in OrderSchedule.objects.filter(template__isnull=True).iterator():
        template_id = template_by_legacy_id.get(schedule.id)
        if template_id is None:
            continue
        schedule.template_id = template_id
        schedule.save(update_fields=["template", "updated_at"])
        linked += 1


def _unlink_existing_schedules(apps, schema_editor):  # type: ignore[no-untyped-def]
    OrderSchedule = apps.get_model("recurring_orders", "OrderSchedule")
    OrderSchedule.objects.filter(template__isnull=False).update(template=None)


class Migration(migrations.Migration):
    dependencies = [
        ("recurring_orders", "0004_backfill_schedule_templates"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderschedule",
            name="template",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="schedules_via_new",
                to="recurring_orders.scheduletemplate",
            ),
        ),
        migrations.AddIndex(
            model_name="orderschedule",
            index=models.Index(fields=["template"], name="rec_sched_template_idx"),
        ),
        migrations.RunPython(_link_existing_schedules, _unlink_existing_schedules),
    ]
