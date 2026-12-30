"""Cron-entrypoint: draait het echte management-command binnen een
``correlation_scope("cron")`` zodat elke cron-logregel een ``cron-<uuid>`` draagt
en een nachtelijke run als keten terug te volgen is.

Gebruik (via ``scripts/run_cron_command.sh``):

    python manage.py run_cron send_mail_digest
    python manage.py run_cron check_backup_freshness --max-age-hours 2

``run_from_argv`` is bewust overschreven zodat opties van het binnenste command
(zoals ``--max-age-hours``) NIET door ``run_cron`` zelf geparset worden:
``execute_from_command_line`` dispatcht naar het echte command met zijn eigen
arg-parsing. Exit-codes en gedrag blijven gelijk aan direct draaien.

Slot (PLAN_CELERY_BEAT COMMIT_2): naast de flock van de wrapper neemt ``run_cron`` het
Redis-slot dat ook de Beat-route gebruikt. Houdt een andere run het vast, dan
``CRON_OVERGESLAGEN`` en exitcode 0, net als de wrapper.
"""

from __future__ import annotations

from typing import Any

from django.core.management import execute_from_command_line
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.request_id import correlation_scope
from core.services.planning import SLOT_MARGE, limiet_voor, noteer_cron_run, slot, slotnaam


class Command(BaseCommand):
    help = "Draai een management-command binnen een cron-correlation-scope."

    def run_from_argv(self, argv: list[str]) -> None:
        # argv = ["manage.py", "run_cron", "<command>", ...opties]
        inner = argv[2:]
        if not inner:
            raise CommandError("run_cron vereist een command-naam, bv: run_cron send_mail_digest")
        with slot(slotnaam(inner), limiet_voor(inner) + SLOT_MARGE) as genomen:
            if not genomen:
                tijd = timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")
                self.stdout.write(f"CRON_OVERGESLAGEN: {' '.join(inner)} loopt nog ({tijd})")
                return
            with correlation_scope("cron"):
                execute_from_command_line([argv[0], *inner])
            # Alleen na een geslaagde run (een fout eindigt met SystemExit): zo kent de
            # planningscontrole ook de cron-runs, bijv. na terugrollen.
            noteer_cron_run(inner)

    def handle(self, *args: Any, **options: Any) -> None:  # pragma: no cover
        # Niet bereikbaar: run_from_argv dispatcht zelf. Aanwezig voor de
        # BaseCommand-interface en het geval dat iemand run_cron via
        # call_command aanroept.
        raise CommandError("run_cron draait via de CLI, niet via call_command.")
