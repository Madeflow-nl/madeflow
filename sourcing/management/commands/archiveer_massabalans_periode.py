"""Cron: bevries maandelijks de massabalans van de vorige kalendermaand per bio-tenant.

Draait via ``run_cron archiveer_massabalans_periode`` (zie ``scripts/crontab``), maandelijks
op de 1e. Idempotent op periode-niveau: een tenant/periode die al een archief heeft wordt
overgeslagen, zodat een dubbele cron-fire geen extra (ruis-)versie maakt. Demo-tenants vallen
af via ``get_non_demo_tenants()``; een lege/niet-bio massabalans levert geen archief op
(fail-closed in de service). De handmatige "archiveer nu"-knop (C4) maakt wél altijd een
nieuwe versie - die idempotentie zit alleen hier, in de cron.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.logging import get_logger
from sourcing.forms import vorige_maand_range
from sourcing.models import MassabalansArchief
from sourcing.services.massabalans_archief import archiveer_massabalans

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Archiveer (bevries) de massabalans van de vorige kalendermaand per bio-tenant."

    def handle(self, *args: Any, **options: Any) -> None:
        from core.utils import get_non_demo_tenants

        start, end = vorige_maand_range(timezone.localdate())
        gearchiveerd = 0
        overgeslagen_bestaand = 0
        overgeslagen_leeg = 0

        for tenant in get_non_demo_tenants():
            if not tenant.organic_admin_enabled:
                continue
            bestaat = (
                MassabalansArchief.objects.for_tenant(tenant)
                .filter(periode_start=start, periode_end=end)
                .exists()
            )
            if bestaat:
                overgeslagen_bestaand += 1
                logger.info(
                    "massabalans_archief_overslaan_bestaand",
                    tenant_id=tenant.id,
                    periode_start=str(start),
                    periode_end=str(end),
                )
                continue

            archief = archiveer_massabalans(tenant, start, end)
            if archief is None:
                overgeslagen_leeg += 1
                continue

            gearchiveerd += 1
            logger.info(
                "massabalans_archief_aangemaakt",
                tenant_id=tenant.id,
                archief_id=archief.id,
                periode_start=str(start),
                periode_end=str(end),
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Massabalans-archief {start}..{end}: {gearchiveerd} aangemaakt, "
                f"{overgeslagen_bestaand} bestond al, {overgeslagen_leeg} leeg/niet-bio."
            )
        )
