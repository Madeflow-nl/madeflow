"""Data migration: copy reminder_day → reminder_days."""

from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    CustomerAccount = apps.get_model("accounts", "CustomerAccount")
    for account in CustomerAccount.objects.filter(reminder_day__isnull=False):
        account.reminder_days = [account.reminder_day]
        account.save(update_fields=["reminder_days"])


def backwards(apps, schema_editor):
    CustomerAccount = apps.get_model("accounts", "CustomerAccount")
    for account in CustomerAccount.objects.all():
        if account.reminder_days:
            account.reminder_day = account.reminder_days[0]
        else:
            account.reminder_day = None
        account.save(update_fields=["reminder_day"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_add_reminder_days_and_auto_send_invoice"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
