"""Drop stale global unique index on Customer.email.

Migratie 0009 voegde de correcte tenant-scoped constraint toe
(unique_customer_email_per_tenant) maar verwijderde de oude globale
index (customers_customer_email_lower_unique) niet. Die blokkeert
twee tenants met dezelfde klant-email.
"""

from __future__ import annotations

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0010_add_is_system_to_customer"),
    ]

    operations = [
        migrations.RunSQL(
            sql='DROP INDEX IF EXISTS "customers_customer_email_lower_unique";',
            reverse_sql="""
                CREATE UNIQUE INDEX "customers_customer_email_lower_unique"
                ON "customers_customer" (LOWER("email"::text))
                WHERE ("email"::text <> '' AND "email" IS NOT NULL);
            """,
        ),
    ]
