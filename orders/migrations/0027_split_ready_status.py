"""Split 'ready' status into 'ready_pickup' and 'ready_shipping'."""

from __future__ import annotations

from django.db import migrations, models


def split_ready_status(apps, schema_editor):
    """Migrate existing 'ready' orders to ready_pickup or ready_shipping."""
    Order = apps.get_model("orders", "Order")
    # Bezorgorders -> ready_shipping
    Order.objects.filter(status="ready", fulfilment_type="delivery").update(status="ready_shipping")
    # Afhaal/toonbank (alles wat overblijft) -> ready_pickup
    Order.objects.filter(status="ready").update(status="ready_pickup")


def merge_ready_status(apps, schema_editor):
    """Reverse: merge ready_pickup and ready_shipping back to ready."""
    Order = apps.get_model("orders", "Order")
    Order.objects.filter(status__in=["ready_pickup", "ready_shipping"]).update(status="ready")


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0026_add_email_idempotency_guards"),
    ]

    operations = [
        migrations.AlterField(
            model_name="order",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Wacht op betaling"),
                    ("processing", "In behandeling"),
                    ("ready_pickup", "Klaar voor afhaal"),
                    ("ready_shipping", "Klaar voor verzending"),
                    ("on-hold", "In de wacht"),
                    ("completed", "Afgerond"),
                    ("cancelled", "Geannuleerd"),
                    ("refunded", "Terugbetaald"),
                    ("failed", "Mislukt"),
                ],
                db_index=True,
                help_text="Order status",
                max_length=50,
            ),
        ),
        migrations.RunPython(split_ready_status, merge_ready_status),
    ]
