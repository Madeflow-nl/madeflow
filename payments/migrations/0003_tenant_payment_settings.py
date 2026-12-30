"""COMMIT_12: TenantPaymentSettings model + data-backfill voor bestaande tenants.

Schema: nieuwe tabel met OneToOne naar Tenant (default `min_online_payment_amount`
= 5.00). Data: voor elke bestaande tenant een record aanmaken zodat de helper
`requires_online_payment(amount, tenant)` direct werkt zonder None-checks.

Backwards: verwijdert alle TenantPaymentSettings (reversible voor lokale dev).
"""

from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def _backfill(apps, schema_editor):  # type: ignore[no-untyped-def]
    Tenant = apps.get_model("core", "Tenant")
    TenantPaymentSettings = apps.get_model("payments", "TenantPaymentSettings")
    existing_tenant_ids = set(TenantPaymentSettings.objects.values_list("tenant_id", flat=True))
    for tenant in Tenant.objects.exclude(pk__in=existing_tenant_ids).iterator():
        TenantPaymentSettings.objects.create(tenant=tenant)


def _reverse_backfill(apps, schema_editor):  # type: ignore[no-untyped-def]
    TenantPaymentSettings = apps.get_model("payments", "TenantPaymentSettings")
    TenantPaymentSettings.objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0048_audit_log"),
        ("payments", "0002_refund"),
    ]

    operations = [
        migrations.CreateModel(
            name="TenantPaymentSettings",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "min_online_payment_amount",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("5.00"),
                        help_text=(
                            "Onder dit bedrag betaalt de klant bij ophalen ipv direct online. "
                            "Voorkomt Mollie-transactiekosten op kleine wijzigingen."
                        ),
                        max_digits=10,
                        validators=[django.core.validators.MinValueValidator(Decimal("0.00"))],
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "tenant",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="payment_settings",
                        to="core.tenant",
                    ),
                ),
            ],
            options={
                "verbose_name": "Tenant payment settings",
                "verbose_name_plural": "Tenant payment settings",
            },
        ),
        migrations.RunPython(_backfill, _reverse_backfill),
    ]
