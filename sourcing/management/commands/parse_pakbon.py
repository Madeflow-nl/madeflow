"""Detached worker: lees een geuploade pakbon-``Levering`` met Claude en vul de regels.

Usage::

    python manage.py parse_pakbon <levering_id>

Draait ``extract_pakbon`` (Claude) -> ``apply_extractie_to_levering``. Fail-closed: een
onleesbare pakbon of een ontbrekende API-key markeert de ``Levering`` als 'mislukt' met
de foto als bewijs. Idempotent (herdraaibaar).

Feedback-lus: zodra er een antwoord van het model is, bewaart de worker de ruwe respons
plus promptversie en model op de ``Levering``. Ook bij ``leesbaar=False``, want juist zo'n
bon wil je later kunnen nakijken. Kwam er geen antwoord (``PakbonExtractError``), dan
blijven de drie velden leeg.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from sourcing.models import Levering, LeveringStatus
from sourcing.services.levering_intake import apply_extractie_to_levering
from sourcing.services.match import apply_matches
from sourcing.services.pakbon_controle_opslag import controleer_levering
from sourcing.services.pakbon_extract import MODEL, PakbonExtractError, extract_pakbon
from sourcing.services.pakbon_prompt import PROMPT_VERSION

# De feedback-lus-velden: wat het model teruggaf, waarmee, en met welke prompt.
LEZING_VELDEN = ["ai_respons", "prompt_versie", "ai_model"]


class Command(BaseCommand):
    help = "Lees een geuploade pakbon-Levering (extract -> regels)."

    def _markeer_mislukt(
        self, levering: Levering, melding: str, *, extra_velden: Sequence[str] = ()
    ) -> None:
        levering.status = LeveringStatus.MISLUKT
        levering.leesfout = melding[:255]
        levering.save(update_fields=["status", "leesfout", *extra_velden])

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("levering_id", type=int)

    def handle(self, *args: Any, **options: Any) -> None:
        levering_id: int = options["levering_id"]
        # tenant-unscoped: detached per-levering worker, id komt van de eigen upload.
        levering = Levering.objects.filter(pk=levering_id).first()
        if levering is None:
            raise CommandError(f"Levering {levering_id} niet gevonden.")
        if not levering.foto:
            raise CommandError(f"Levering {levering_id} heeft geen foto.")
        if levering.status in (LeveringStatus.BEVESTIGD, LeveringStatus.GEANNULEERD):
            # Bevestigd is SKAL-bewijs: een late of dubbele worker vervangt die regels nooit.
            self.stderr.write(f"Pakbon {levering_id} is {levering.status}; niet opnieuw gelezen.")
            return

        try:
            extractie = extract_pakbon(levering.foto.path)
        except PakbonExtractError as exc:
            # Fail-closed: foto blijft bewijs, en het overzicht toont de leesfout.
            self._markeer_mislukt(levering, str(exc))
            self.stderr.write(f"Pakbon {levering_id} niet gelezen: {exc}")
            return

        # Er is een antwoord: bewaar het letterlijk, met de promptversie en het model erbij.
        levering.ai_respons = extractie.ruw or None
        levering.prompt_versie = PROMPT_VERSION
        levering.ai_model = MODEL

        count = apply_extractie_to_levering(levering, extractie)
        if extractie.leesbaar:
            levering.status = LeveringStatus.CONCEPT
            levering.leesfout = ""
            levering.save(update_fields=["status", "leesfout", *LEZING_VELDEN])
        else:
            self._markeer_mislukt(levering, "Pakbon niet leesbaar.", extra_velden=LEZING_VELDEN)
        matched = apply_matches(levering)
        controle = controleer_levering(levering)
        status = controle.status if controle is not None else "niet gecontroleerd"
        self.stdout.write(
            f"Pakbon {levering_id}: {count} regels, {matched} gematcht, controle {status}."
        )
