"""Dagelijks: meld bio-certificaten die binnen 60 dagen verlopen (docs/features/winkelpaginas.md)."""

from __future__ import annotations

import logging
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core.models import Tenant

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Zet of sluit de melding voor bio-certificaten die binnenkort verlopen"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")

    def handle(self, *args: Any, **options: Any) -> None:
        from sourcing.services.certificaat_verloop import meld_verlopende_certificaten

        tenants = Tenant.objects.filter(is_demo=False, organic_admin_enabled=True)
        if options.get("tenant"):
            tenants = tenants.filter(slug=options["tenant"])
        for tenant in tenants:
            try:
                aantal = meld_verlopende_certificaten(tenant)
                self.stdout.write(f"{tenant.slug}: {aantal} verlopend")
            except Exception:
                # Isoleer per tenant: een fout bij A mag de run voor B niet stoppen.
                logger.exception("check_biocertificaten faalde voor tenant %s", tenant.slug)
                self.stderr.write(f"Fout bij tenant {tenant.slug}")
