"""Detached worker: lees een geuploade ``Inkoopfactuur`` met Claude en vul de regels.

Usage::

    python manage.py parse_factuur <factuur_id>

Draait ``extract_factuur`` (Claude) -> ``apply_extractie_to_factuur`` -> koppelen aan de
leveringen die de bakker zelf vastlegde. Fail-closed: een onleesbare factuur of een
ontbrekende API-key markeert de factuur als 'mislukt', met het bestand als bewijs.
Idempotent (herdraaibaar).
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from sourcing.models import FactuurStatus, Inkoopfactuur
from sourcing.services.factuur_extract import extract_factuur
from sourcing.services.factuur_intake import apply_extractie_to_factuur
from sourcing.services.factuur_match import koppel_factuurregels
from sourcing.services.pakbon_extract import PakbonExtractError


class Command(BaseCommand):
    help = "Lees een geuploade inkoopfactuur (extract -> regels -> koppelen)."

    def _markeer_mislukt(self, factuur: Inkoopfactuur, melding: str) -> None:
        factuur.status = FactuurStatus.MISLUKT
        factuur.leesfout = melding[:255]
        factuur.save(update_fields=["status", "leesfout", "updated_at"])

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("factuur_id", type=int)

    def handle(self, *args: Any, **options: Any) -> None:
        factuur_id: int = options["factuur_id"]
        # tenant-unscoped: detached per-factuur worker, id komt van de eigen upload.
        factuur = Inkoopfactuur.objects.filter(pk=factuur_id).first()
        if factuur is None:
            raise CommandError(f"Factuur {factuur_id} niet gevonden.")
        if not factuur.bestand:
            raise CommandError(f"Factuur {factuur_id} heeft geen bestand.")

        try:
            extractie = extract_factuur(factuur.bestand.path)
        except PakbonExtractError as exc:
            # Fail-closed: het bestand blijft bewijs en de leesfout staat op het scherm.
            self._markeer_mislukt(factuur, str(exc))
            self.stderr.write(f"Factuur {factuur_id} niet gelezen: {exc}")
            return

        aantal = apply_extractie_to_factuur(factuur, extractie)
        if not extractie.leesbaar:
            self._markeer_mislukt(factuur, "Factuur niet leesbaar.")
            return

        factuur.status = FactuurStatus.CONCEPT
        factuur.leesfout = ""
        factuur.save(update_fields=["status", "leesfout", "updated_at"])
        afstemming = koppel_factuurregels(factuur)
        gekoppeld = sum(1 for regel in afstemming if regel.leveringsregel is not None)
        self.stdout.write(f"Factuur {factuur_id}: {aantal} regels, {gekoppeld} gekoppeld.")
