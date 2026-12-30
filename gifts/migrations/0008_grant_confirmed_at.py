"""GiftGrant.confirmed_at: alleen bevestigde rechten tellen tegen de limiet (BakteamROOD okt 2026, B9).

Additief (nullable). Bestaande rechten krijgen ``issued_at`` als bevestigmoment,
behalve eigen aanmeldingen waarvan de nieuwsbriefaanmelding nog op bevestiging
wacht: die zijn nooit bevestigd en tellen voortaan niet meer mee.
"""

from __future__ import annotations

from typing import Any

from django.db import migrations, models
from django.db.models.functions import Lower, Trim


def backfill_confirmed_at(apps: Any, schema_editor: Any) -> None:
    GiftGrant = apps.get_model("gifts", "GiftGrant")
    NewsletterConsent = apps.get_model("customers", "NewsletterConsent")
    for grant in GiftGrant.objects.filter(confirmed_at__isnull=True).iterator():
        pending = (
            grant.source == "signup"
            and NewsletterConsent.objects.annotate(mailbox=Lower(Trim("email")))
            .filter(
                tenant_id=grant.tenant_id,
                mailbox=grant.email.strip().lower(),
                status="pending",
            )
            .exists()
        )
        if not pending:
            GiftGrant.objects.filter(pk=grant.pk).update(confirmed_at=grant.issued_at)


class Migration(migrations.Migration):
    dependencies = [
        ("customers", "0018_newsletterconsent_voornaam"),
        ("gifts", "0007_order_line"),
    ]

    operations = [
        migrations.AddField(
            model_name="giftgrant",
            name="confirmed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_confirmed_at, migrations.RunPython.noop),
    ]
