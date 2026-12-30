"""Draai de simulatorproef van CCV en vergelijk met de nabootsing (CCV_11).

Gebruik: ``manage.py ccv_simulator_proef --tenant <slug>``. Per simulatorbedrag start het
commando een terminalbetaling bij CCV met de testsleutel van die bakkerij, leest de uitkomst
en legt die naast wat de nabootsing voor hetzelfde bedrag doet
(``payments.ccv_simulator_proef.observe_fake``).

Veilig:
- Alleen met een testsleutel (``t_``), ook als ``CCV_LIVE_KEYS_ALLOWED`` aan staat: dit
  commando mag nooit een echte betaling starten.
- De sleutel is die van de genoemde bakkerij en komt in geen uitvoer of rapport.
- Er wordt niets in de database geschreven; er ontstaat geen bestelling en geen betaling.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from payments.ccv_client import TEST_KEY_PREFIX, CcvClient
from payments.ccv_simulator_proef import (
    ALL_AMOUNTS,
    DEFAULT_MAX_SECONDS,
    compare,
    observe_fake,
    run_case,
)
from payments.models import MollieTerminal, TenantPaymentSettings


class Command(BaseCommand):
    help = "Vergelijk de CCV-simulator (testsleutel) met de nagebootste CCV, per simulatorbedrag."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Slug van de bakkerij.")
        parser.add_argument("--terminal-id", default="", help="Terminal-id van de simulator.")
        parser.add_argument("--management-system-id", default="")
        parser.add_argument(
            "--bedragen", default="", help="Komma-gescheiden hele bedragen; leeg = de hele tabel."
        )
        parser.add_argument("--max-seconden", type=int, default=DEFAULT_MAX_SECONDS)
        parser.add_argument("--uit", default="", help="Schrijf het rapport als JSON naar dit pad.")

    def handle(self, *args: Any, **options: Any) -> None:
        # audit: geen gebruikersactie - beheerproef tegen de simulator; schrijft niets weg
        amounts = _amounts(options["bedragen"])
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError("Onbekende bakkerij.")
        settings = TenantPaymentSettings.objects.filter(tenant=tenant).first()
        api_key = settings.ccv_api_key if settings is not None else ""
        if not api_key.startswith(TEST_KEY_PREFIX):
            raise CommandError(
                "Deze bakkerij heeft geen CCV-testsleutel. De proef draait alleen met een "
                "testsleutel en start nooit een echte betaling."
            )
        terminal_id, management_system_id = _terminal(tenant, options)
        client = CcvClient(api_key)

        cases = []
        afwijkend = 0
        for amount in amounts:
            real = run_case(
                client,
                amount,
                terminal_id=terminal_id,
                management_system_id=management_system_id,
                wait=time.sleep,
                max_seconds=options["max_seconden"],
            )
            differences = compare(real, observe_fake(amount))
            afwijkend += 1 if differences else 0
            uitkomst = real.final_status or real.start
            if differences:
                self.stdout.write(self.style.WARNING(f"EUR {amount:>3}  VERSCHIL  {uitkomst}"))
                for verschil in differences:
                    self.stdout.write(
                        f"          {verschil.field}: simulator '{verschil.real}', "
                        f"nabootsing '{verschil.fake}'"
                    )
            else:
                self.stdout.write(f"EUR {amount:>3}  gelijk    {uitkomst}")
            cases.append(
                {
                    "amount": amount,
                    "observed": asdict(real),
                    "differences": [
                        {"field": v.field, "real": v.real, "fake": v.fake} for v in differences
                    ],
                }
            )

        if afwijkend:
            self.stdout.write(
                self.style.WARNING(f"{afwijkend} van {len(amounts)} bedragen wijkt af.")
            )
        else:
            self.stdout.write(self.style.SUCCESS("Geen verschillen met de nabootsing."))
        if options["uit"]:
            Path(options["uit"]).write_text(
                json.dumps({"tenant": tenant.slug, "cases": cases}, indent=2, ensure_ascii=False)
            )
            self.stdout.write(f"Rapport: {options['uit']}")


def _amounts(raw: str) -> tuple[int, ...]:
    if not raw.strip():
        return ALL_AMOUNTS
    try:
        amounts = tuple(int(part) for part in raw.split(","))
    except ValueError as exc:
        raise CommandError("Bedragen zijn hele getallen, gescheiden door komma's.") from exc
    if any(amount <= 0 for amount in amounts):
        raise CommandError("Een bedrag moet groter dan nul zijn.")
    return amounts


def _terminal(tenant: Tenant, options: dict[str, Any]) -> tuple[str, str]:
    """Het opgegeven terminal-id, of anders de ene CCV-terminal van deze bakkerij."""
    if options["terminal_id"]:
        return options["terminal_id"], options["management_system_id"]
    terminals = list(
        MollieTerminal.objects.for_tenant(tenant).filter(provider=MollieTerminal.PROVIDER_CCV)[:2]
    )
    if len(terminals) != 1:
        raise CommandError(
            "Geef --terminal-id mee: deze bakkerij heeft geen of meer dan één CCV-terminal."
        )
    return str(terminals[0].mollie_terminal_id), str(terminals[0].management_system_id)
