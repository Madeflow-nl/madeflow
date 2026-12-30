"""Datamigratie: bestaande Tenant.vacation_* omzetten naar een blokkerende Announcement.

Draait vóór de read-side overschakelt (COMMIT_5), zodat actieve vakanties niet
verdwijnen. Idempotent: een tweede run maakt geen duplicaat. Via historische models
(apps.get_model), geen schemawijziging, Tenant.vacation_* blijven ongemoeid.
"""

from django.db import migrations


def vacation_to_closure(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    Announcement = apps.get_model("announcements", "Announcement")

    tenants = Tenant.objects.filter(
        vacation_mode=True,
        vacation_start__isnull=False,
        vacation_end__isnull=False,
    )
    for tenant in tenants:
        # Idempotentie-marker: bestaat er al een blokkerende mededeling voor exact deze periode?
        already = Announcement.objects.filter(
            tenant=tenant,
            blocks_orders=True,
            start_date=tenant.vacation_start,
            end_date=tenant.vacation_end,
        ).exists()
        if already:
            continue

        message = (tenant.vacation_message or "").strip()
        has_message = bool(message)
        if has_message:
            body = message
        else:
            body = (
                f"Wij zijn gesloten van {tenant.vacation_start.strftime('%d-%m-%Y')} "
                f"tot en met {tenant.vacation_end.strftime('%d-%m-%Y')}."
            )

        Announcement.objects.create(
            tenant=tenant,
            title="Vakantie",
            body=body,
            start_date=tenant.vacation_start,
            end_date=tenant.vacation_end,
            blocks_orders=True,
            show_on_website=has_message,
            is_active=True,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("announcements", "0002_announcement_blocks_orders_and_more"),
        ("core", "0005_tenant_extended_fields"),
    ]

    operations = [
        migrations.RunPython(vacation_to_closure, migrations.RunPython.noop),
    ]
