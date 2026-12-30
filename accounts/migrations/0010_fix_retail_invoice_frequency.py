"""Set invoice_frequency='manual' for existing retail CustomerAccounts."""

from django.db import migrations


def fix_retail_invoice_frequency(apps, schema_editor):
    CustomerAccount = apps.get_model("accounts", "CustomerAccount")
    updated = (
        CustomerAccount.objects.filter(
            customer__price_category__slug="retail",
        )
        .exclude(
            invoice_frequency="manual",
        )
        .update(
            invoice_frequency="manual",
            next_invoice_date=None,
        )
    )
    if updated:
        print(f"\n  Updated {updated} retail account(s) to invoice_frequency='manual'")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0009_customeraccount_consumer_welcome_sent_at"),
    ]

    operations = [
        migrations.RunPython(fix_retail_invoice_frequency, migrations.RunPython.noop),
    ]
