"""Backfill auto_send_invoice voor bestaande on_account-klanten.

Gedrag-behoudend: zet ``CustomerAccount.auto_send_invoice=True`` voor actieve
on_account-klanten van tenants waar ``auto_send_invoices=True``. Zo valt het
auto-versturen niet stil zodra de cron (latere commit) de per-klant-vlag gaat
eisen. Tenant-bewust en idempotent; demo-tenants blijven ongemoeid.
"""

from django.db import migrations


def backfill_auto_send_invoice(apps, schema_editor):
    Tenant = apps.get_model("core", "Tenant")
    CustomerAccount = apps.get_model("accounts", "CustomerAccount")

    total = 0
    tenant_ids = Tenant.objects.filter(auto_send_invoices=True, is_demo=False).values_list(
        "pk", flat=True
    )
    for tenant_id in tenant_ids:
        total += CustomerAccount.objects.filter(
            tenant_id=tenant_id,
            is_active=True,
            allows_on_account=True,
            auto_send_invoice=False,
        ).update(auto_send_invoice=True)

    if total:
        print(f"\n  Backfilled auto_send_invoice for {total} account(s)")
    return total


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0013_customeraccount_discount_fields"),
        ("core", "0032_tenant_auto_send_invoices_tenant_invoice_day_of_week"),
    ]

    operations = [
        migrations.RunPython(backfill_auto_send_invoice, migrations.RunPython.noop),
    ]
