"""Melding voor een cron-taak die niet netjes eindigde (aangeroepen door run_cron_command.sh).

Aanleiding 21 dec 2026: de kernel schoot de verzamelfactuur-run af (OOM, rc 137) en er was
nergens een spoor. Nu: een ERROR-logregel en een Sentry-bericht voor elke taak, een
platformmail, en voor ``generate_invoices`` per tenant de toets of de run iets liet liggen
(melding in de backoffice, zie ``orders.services.factuurrun_bewaking``).

De meldlogica zelf staat in ``core.services.planning.meld_afgebroken`` (ook gebruikt door de
Beat-route). Moet zelf altijd rc 0 geven en mag nooit iets maken, mailen of betalen buiten de melding.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core.services.planning import meld_afgebroken

# Exitcode van run_cron_command.sh als er binnen de wachttijd geen globaal cron-slot vrijkwam.
RC_GEEN_SLOT = 75


def _reden(rc: int) -> str:
    if rc == RC_GEEN_SLOT:
        return "niet gestart: geen vrij cron-slot (te veel taken tegelijk)"
    if rc == 124:
        return "tijdslimiet"
    if rc > 128:
        sig = rc - 128
        return f"signaal {sig}" + (" (kill, meestal geheugen vol)" if sig == 9 else "")
    return f"exitcode {rc}"


class Command(BaseCommand):
    help = "Meld een afgebroken cron-taak (Sentry, platformmail, factuurrun-toets)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--rc", type=int, required=True)
        parser.add_argument("taak", nargs="+")

    def handle(self, *args: Any, **options: Any) -> None:
        rc: int = options["rc"]
        argv: list[str] = options["taak"]
        reden = _reden(rc)
        gevonden = meld_afgebroken(argv, reden, rc=rc)
        taak = " ".join(argv)
        self.stdout.write(f"CRON_MELDING: {taak} rc={rc} ({reden}), achterstand={gevonden}")
