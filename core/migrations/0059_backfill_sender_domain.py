from __future__ import annotations

from django.db import migrations
from django.db.models import F


def backfill_sender_domain(apps, schema_editor):
    """Vul lege ``sender_domain`` vanuit ``mailgun_domain`` (additief).

    Maakt de Postmark-From van shared tenants consistent en de latere
    ``mailgun_domain``-drop (C3b) triviaal. Raakt nooit een al-gezette
    ``sender_domain`` (geen overschrijven).
    """
    Tenant = apps.get_model("core", "Tenant")
    Tenant.objects.filter(sender_domain="").exclude(mailgun_domain="").update(
        sender_domain=F("mailgun_domain")
    )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0058_merge_20260627_1203"),
    ]

    operations = [
        # reverse = noop: de backfill is additief en niet te ontrafelen (zet niets leeg).
        migrations.RunPython(backfill_sender_domain, migrations.RunPython.noop),
    ]
