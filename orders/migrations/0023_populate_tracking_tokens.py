"""Data migration: populate tracking_token for existing orders."""

import hashlib
import uuid as uuid_mod

from django.db import migrations


def populate_tracking_tokens(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    for order in Order.objects.filter(tracking_token__isnull=True).iterator():
        new_token = uuid_mod.uuid4()
        order.tracking_token = new_token
        order.tracking_token_hash = hashlib.sha256(str(new_token).encode()).hexdigest()
        order.save(update_fields=["tracking_token", "tracking_token_hash"])


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0022_add_tracking_token"),
    ]

    operations = [
        migrations.RunPython(
            populate_tracking_tokens,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
