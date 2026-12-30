"""Planningscontrole (PLAN_CELERY_BEAT COMMIT_8): welke geplande taak liep te lang niet?

Draait elk kwartier via Beat (``core/planning.py``). Schrijft ``planning:controle`` in Redis;
de kwartiercontrole (``deploy/beveiligingsmelding/lees.sh``) leest die en meldt achterstand, of
dat de controle zelf stil staat (dan plant Beat niet of draait de worker niet).
"""

from __future__ import annotations

import json
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.services.planning import schrijf_controle


class Command(BaseCommand):
    help = "Controleer of elke geplande taak op tijd liep en zet de uitkomst in Redis."

    def handle(self, *args: Any, **options: Any) -> None:
        uitkomst = schrijf_controle(settings.PLANNING_PROFIEL, timezone.now())
        self.stdout.write(f"PLANNING_CONTROLE: {json.dumps(uitkomst)}")
