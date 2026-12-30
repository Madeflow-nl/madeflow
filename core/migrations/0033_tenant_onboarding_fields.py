"""Add onboarding_completed and onboarding_step to Tenant."""

from __future__ import annotations

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0032_tenant_auto_send_invoices_tenant_invoice_day_of_week"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="onboarding_completed",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="tenant",
            name="onboarding_step",
            field=models.PositiveSmallIntegerField(default=0),
        ),
    ]
