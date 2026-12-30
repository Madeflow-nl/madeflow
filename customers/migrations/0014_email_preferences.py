"""E-mailvoorkeuren op Customer: twee toggles + uniek afmeld-token (3-staps).

Het token-veld wordt additief uitgerold conform het patroon van
orders/migrations/0022 + 0023: eerst nullable+unique toevoegen, dan per rij
een uuid4() backfillen, dan pas naar null=False met default. NOOIT unique+default
in één AddField op een tabel met bestaande rijen.
"""

import uuid

from django.db import migrations, models


def populate_email_pref_tokens(apps, schema_editor):
    Customer = apps.get_model("customers", "Customer")
    for customer in Customer.objects.filter(email_pref_token__isnull=True).iterator():
        customer.email_pref_token = uuid.uuid4()
        customer.save(update_fields=["email_pref_token"])


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0013_customer_is_archived"),
    ]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="baking_reminder_enabled",
            field=models.BooleanField(
                default=True,
                help_text="Klant wil bakherinneringen ontvangen.",
            ),
        ),
        migrations.AddField(
            model_name="customer",
            name="review_request_enabled",
            field=models.BooleanField(
                default=True,
                help_text="Klant wil review-verzoeken ontvangen.",
            ),
        ),
        # Stap 1: nullable + unique (NULL != NULL, dus veilig op een gevulde tabel).
        migrations.AddField(
            model_name="customer",
            name="email_pref_token",
            field=models.UUIDField(null=True, unique=True),
        ),
        # Stap 2: backfill een uniek token per bestaande klant.
        migrations.RunPython(
            populate_email_pref_tokens,
            reverse_code=migrations.RunPython.noop,
        ),
        # Stap 3: definitieve vorm, gelijk aan het model.
        migrations.AlterField(
            model_name="customer",
            name="email_pref_token",
            field=models.UUIDField(default=uuid.uuid4, unique=True),
        ),
    ]
