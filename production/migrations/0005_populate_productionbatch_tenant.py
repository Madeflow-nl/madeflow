"""Populate tenant FK on ProductionBatch from pickup_location.tenant."""

from django.db import migrations


def populate_tenant(apps, schema_editor):
    ProductionBatch = apps.get_model("production", "ProductionBatch")
    for batch in ProductionBatch.objects.filter(tenant__isnull=True).select_related(
        "pickup_location"
    ):
        if batch.pickup_location_id:
            batch.tenant_id = batch.pickup_location.tenant_id
            batch.save(update_fields=["tenant_id"])
        else:
            # Batches without location — assign to first tenant
            Tenant = apps.get_model("core", "Tenant")
            batch.tenant = Tenant.objects.first()
            batch.save(update_fields=["tenant_id"])


class Migration(migrations.Migration):
    dependencies = [
        ("production", "0004_add_tenant_to_productionbatch_nullable"),
    ]

    operations = [
        migrations.RunPython(populate_tenant, migrations.RunPython.noop),
    ]
