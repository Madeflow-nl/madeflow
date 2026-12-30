"""Jaarlijkse controle of het aankomende schooljaar in de statische vakantie-JSON zit.

Verouderings-vangnet: zonder verse data lopen de regio-vakantie-features stil scheef.
Bij een ontbrekend aankomend schooljaar: ``logger.warning`` (hits de logs/Sentry) plus
een activity-log per forecasting-enabled tenant zodat het in het support-snapshot opduikt.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Tenant
from core.services.activity_log import log_activity
from forecasting.services.calendar_features import available_school_years, school_year_for

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Waarschuw als het aankomende schooljaar ontbreekt in de schoolvakantie-JSON"

    def handle(self, *args: Any, **options: Any) -> None:
        aankomend = school_year_for(timezone.localdate() + timedelta(days=365))
        if aankomend in available_school_years():
            self.stdout.write(f"Schoolvakantie-data compleet t/m {aankomend}")
            return

        logger.warning(
            "Schoolvakantie-data mist het aankomende schooljaar %s; ververs "
            "forecasting/data/schoolvakanties_nl.json",
            aankomend,
        )
        self.stderr.write(f"Schoolvakantie-data mist schooljaar {aankomend}")
        for tenant in Tenant.objects.filter(is_demo=False, forecasting_enabled=True):
            log_activity(
                tenant=tenant,
                actor=None,
                action="forecasting_schoolvakantie_stale",
                target_type="forecasting",
                target_label=f"Schooljaar {aankomend} ontbreekt",
                changes={"ontbrekend_schooljaar": aankomend},
            )
