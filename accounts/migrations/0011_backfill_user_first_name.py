"""Backfill User.first_name from Customer.name for existing accounts."""

from django.db import migrations


def backfill_first_name(apps, schema_editor):
    CustomerAccount = apps.get_model("accounts", "CustomerAccount")
    User = apps.get_model("auth", "User")

    accounts = CustomerAccount.objects.filter(user__first_name="").select_related(
        "user", "customer"
    )
    updated = 0
    for account in accounts:
        name = (account.customer.name or "").strip()
        if not name:
            continue
        first_name = name.split()[0]
        User.objects.filter(pk=account.user_id).update(first_name=first_name)
        updated += 1

    if updated:
        print(f"\n  Backfilled first_name for {updated} user(s)")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0010_fix_retail_invoice_frequency"),
    ]

    operations = [
        migrations.RunPython(backfill_first_name, migrations.RunPython.noop),
    ]
