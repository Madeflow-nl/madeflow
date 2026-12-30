"""Print de broodaantallen per productiedag als ``PLAN[[datum, aantal], ...]``.

    python manage.py bakplan_volumes --tenant-slug <slug> --categorie brood --dagen 14

Forced command van de bakplan-sleutel (energie-server): die kan zo alleen dit lezen, geen
Django-shell. Leest alleen; op PostgreSQL in een read-only transactie.
Zie production/services/bakplan_volumes.py en docs/features/bakplan-volumes.md.
"""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import connection, transaction

from core.models import Tenant
from production.services.bakplan_volumes import bakplan_volumes


class Command(BaseCommand):
    help = "Broodaantallen per productiedag voor het bakplan (alleen lezen)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant-slug", required=True)
        parser.add_argument("--categorie", default="brood")
        parser.add_argument("--dagen", type=int, default=14)

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant_slug"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug '{options['tenant_slug']}'.")
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")
            rijen = bakplan_volumes(tenant, options["categorie"], options["dagen"])
        self.stdout.write("PLAN" + json.dumps([[d.isoformat(), n] for d, n in rijen]))
