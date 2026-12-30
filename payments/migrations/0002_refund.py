"""Refund model voor lokale spiegeling van Mollie refund-resource.

Strikt additief: alleen nieuwe tabel ``payments_refund``, geen wijziging op
``Payment``-kolommen. Veilig om uit te rollen zonder downtime.
"""

from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Refund",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "mollie_refund_id",
                    models.CharField(
                        blank=True,
                        db_index=True,
                        help_text=(
                            "Mollie refund ID (e.g., re_U37iSQKcJP). "
                            "Set after creation at Mollie."
                        ),
                        max_length=50,
                        null=True,
                        unique=True,
                    ),
                ),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2,
                        help_text="Refund amount in EUR.",
                        max_digits=10,
                        validators=[django.core.validators.MinValueValidator(Decimal("0.01"))],
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("queued", "Queued"),
                            ("pending", "Pending"),
                            ("processing", "Processing"),
                            ("refunded", "Refunded"),
                            ("failed", "Failed"),
                            ("canceled", "Canceled"),
                        ],
                        db_index=True,
                        default="queued",
                        help_text="Current refund status (Mollie spelling).",
                        max_length=20,
                    ),
                ),
                (
                    "reason",
                    models.CharField(
                        blank=True,
                        help_text="Reason as passed to Mollie (description field).",
                        max_length=255,
                    ),
                ),
                (
                    "metadata",
                    models.JSONField(
                        blank=True,
                        default=dict,
                        help_text=(
                            "Refund metadata: idempotency_key (UUID), raw Mollie "
                            "response, errors."
                        ),
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "payment",
                    models.ForeignKey(
                        help_text="The Payment record this refund belongs to.",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="refunds",
                        to="payments.payment",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "indexes": [
                    models.Index(fields=["status"], name="payments_re_status_idx"),
                    models.Index(fields=["payment"], name="payments_re_payment_idx"),
                ],
            },
        ),
    ]
