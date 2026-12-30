"""Elk uur: gewijzigde winkelpagina's aan IndexNow doorgeven (docs/features/winkelpaginas.md)."""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand

from core.models import Tenant

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Stuur de IndexNow-wachtrij per bakkerij door"

    def handle(self, *args: Any, **options: Any) -> None:
        from shop.services.indexnow import verstuur

        if not settings.INDEXNOW_KEY:
            return
        for tenant in Tenant.objects.filter(is_demo=False, winkelpaginas_aan=True):
            try:
                aantal = verstuur(tenant)
                if aantal:
                    self.stdout.write(f"{tenant.slug}: {aantal} adressen doorgegeven")
            except Exception:
                # Isoleer per tenant: een fout bij A mag de run voor B niet stoppen.
                logger.exception("ping_indexnow faalde voor tenant %s", tenant.slug)
