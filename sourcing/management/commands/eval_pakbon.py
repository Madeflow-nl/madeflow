"""Eval-tooling voor de pakbonlezing: leespakketten schrijven en antwoorden scoren.

Usage::

    python manage.py eval_pakbon pakket --uit /tmp/eval [--bon 10]
    python manage.py eval_pakbon score --in /tmp/eval

``pakket`` schrijft per bon precies wat de app naar het model zou sturen (de system-prompt,
het output-schema en het beeld) plus een vaste agent-brief. Een blinde agent leest die map en
zet zijn JSON in ``antwoord.json``; ``score`` legt dat naast ``eval/waarheid.json``.

Dit command doet **geen** API-call, geen netwerk en schrijft niets in de database: de meting
moet gratis en herhaalbaar zijn. Blind betekent: de agent ziet nooit de waarheid, dus een
pakket-map met een ``waarheid.json`` erin wordt geweigerd.

# audit: geen gebruikersactie - eval-tooling
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from sourcing.eval.vergelijk import BonScore, tabel_regels, vergelijk_bon
from sourcing.services.pakbon_beeld import voorbewerk
from sourcing.services.pakbon_extract import MAX_LANGE_ZIJDE, PakbonRegel, _to_extractie
from sourcing.services.pakbon_normalize import normaliseer_regel
from sourcing.services.pakbon_prompt import PAKBON_PROMPT, PAKBON_SCHEMA, PROMPT_VERSION

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
WAARHEID_PAD = EVAL_DIR / "waarheid.json"
BONNEN_DIR = EVAL_DIR / "bonnen"

INSTRUCTIE = """# Leesopdracht pakbon

Je leest één gefotografeerde pakbon. Je hebt drie bestanden in deze map:

- `prompt.txt` - de system-prompt die de app gebruikt. Volg die letterlijk.
- `schema.json` - het output-schema. Je antwoord moet daaraan voldoen.
- `beeld.jpg` - de foto van de pakbon, precies zoals de app hem verstuurt (rechtop gezet
  en geschaald naar de modellimiet).

Schrijf je antwoord als **uitsluitend JSON** (geen uitleg, geen markdown-hekjes) naar
`antwoord.json` in deze map. Verzin niets: staat een waarde niet op de bon, laat het veld
dan leeg volgens het schema.

Je weet niet wat het juiste antwoord is en je hoeft het niet te controleren: deze map bevat
geen waarheid. Lees de bon zoals hij er staat.
"""


def laad_bonnen(pad: Path | None = None) -> list[dict[str, Any]]:
    """Lees ``waarheid.json``; fail-closed bij een ontbrekend of kapot bestand."""
    pad = pad if pad is not None else WAARHEID_PAD
    try:
        data = json.loads(pad.read_text())
    except FileNotFoundError as exc:
        raise CommandError(f"Waarheid niet gevonden: {pad}") from exc
    except json.JSONDecodeError as exc:
        raise CommandError(f"Waarheid is geen geldige JSON: {exc}") from exc
    bonnen: list[dict[str, Any]] = list(data.get("bonnen") or [])
    return bonnen


def map_naam(bon: dict[str, Any]) -> str:
    return f"bon_{bon.get('bon_id')}"


def kies_bonnen(
    bonnen: list[dict[str, Any]], *, bon_filter: str | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """De bonnen die meetellen, plus een melding per bon die afvalt.

    Alleen ``transcriptie == "geverifieerd"`` telt mee: een bon waarvan de waarheid nog niet
    tegen de foto is nagelopen zou de lat zelf onbetrouwbaar maken.
    """
    gekozen: list[dict[str, Any]] = []
    meldingen: list[str] = []
    for bon in bonnen:
        if bon_filter and bon_filter not in {str(bon.get("bon_id")), str(bon.get("bestand"))}:
            continue
        staat = str(bon.get("transcriptie") or "open")
        if staat != "geverifieerd":
            meldingen.append(f"bon {bon.get('bon_id')}: waarheid nog {staat}, overgeslagen")
            continue
        gekozen.append(bon)
    return gekozen, meldingen


def _weiger_waarheid_in_map(pad: Path) -> None:
    """Een gelekte waarheid maakt de meting waardeloos: dan liever geen meting."""
    if any(pad.rglob("waarheid.json")):
        raise CommandError(
            f"{pad} bevat een waarheid.json. De agent moet blind lezen; haal het bestand weg."
        )


def lees_antwoord(bon_map: Path, *, document_bio: bool = False) -> list[PakbonRegel] | None:
    """Het agent-antwoord langs dezelfde weg als de worker: ``_to_extractie`` + normalisatie.

    ``None`` = deze bon is niet gelezen (geen bestand, geen geldige JSON, of het model zei
    zelf dat de bon onleesbaar was). Dat is een uitslag, geen crash.
    """
    pad = bon_map / "antwoord.json"
    try:
        raw = json.loads(pad.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    extractie = _to_extractie(raw)
    if not extractie.leesbaar:
        return None
    bio = document_bio or extractie.document_bio
    return [normaliseer_regel(regel, document_bio=bio) for regel in extractie.regels]


class Command(BaseCommand):
    help = "Eval-set pakbonlezing: leespakketten schrijven (pakket) of antwoorden scoren (score)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("modus", choices=["pakket", "score"])
        parser.add_argument("--uit", dest="uit", help="Doelmap voor de leespakketten.")
        parser.add_argument("--in", dest="in_map", help="Map met de agent-antwoorden.")
        parser.add_argument("--bon", dest="bon", help="Eén bon (bon_id of bestandsnaam).")

    def handle(self, *args: Any, **options: Any) -> None:
        bonnen, meldingen = kies_bonnen(laad_bonnen(), bon_filter=options.get("bon"))
        for melding in meldingen:
            self.stdout.write(melding)
        if options["modus"] == "pakket":
            self._pakket(bonnen, options.get("uit"))
        else:
            self._score(bonnen, options.get("in_map"))

    def _pakket(self, bonnen: list[dict[str, Any]], uit: str | None) -> None:
        if not uit:
            raise CommandError("pakket vereist --uit <map>.")
        doel = Path(uit)
        doel.mkdir(parents=True, exist_ok=True)
        _weiger_waarheid_in_map(doel)
        schema = json.dumps(PAKBON_SCHEMA, indent=2, ensure_ascii=False)
        geschreven = 0
        for bon in bonnen:
            foto = BONNEN_DIR / str(bon.get("bestand") or "")
            if not foto.is_file():
                self.stdout.write(
                    f"bon {bon.get('bon_id')}: foto ontbreekt ({foto.name}); "
                    "draai scripts/haal_eval_bonnen.sh"
                )
                continue
            bon_map = doel / map_naam(bon)
            bon_map.mkdir(parents=True, exist_ok=True)
            (bon_map / "prompt.txt").write_text(PAKBON_PROMPT)
            (bon_map / "schema.json").write_text(schema)
            (bon_map / "instructie.md").write_text(INSTRUCTIE)
            # Het voorbewerkte beeld, niet de bestandsbytes: de meting moet de app-weg
            # volgen, en de app stuurt het beeld rechtop en op de modellimiet.
            (bon_map / "beeld.jpg").write_bytes(voorbewerk(foto, max_lange_zijde=MAX_LANGE_ZIJDE))
            geschreven += 1
        if not geschreven:
            self.stdout.write("Geen enkel leespakket geschreven (geen bon met foto en waarheid).")
            return
        self.stdout.write(
            f"{geschreven} leespakket(ten) in {doel} "
            f"(prompt {PROMPT_VERSION}, beeld op {MAX_LANGE_ZIJDE} px)."
        )

    def _score(self, bonnen: list[dict[str, Any]], in_map: str | None) -> None:
        if not in_map:
            raise CommandError("score vereist --in <map>.")
        bron = Path(in_map)
        if not bron.is_dir():
            raise CommandError(f"{bron} is geen map.")
        _weiger_waarheid_in_map(bron)
        scores: list[BonScore] = []
        for bon in bonnen:
            gelezen = lees_antwoord(bron / map_naam(bon))
            scores.append(vergelijk_bon(bon, gelezen))
        if not scores:
            self.stdout.write("Niets te scoren.")
            return
        for regel in tabel_regels(scores):
            self.stdout.write(regel)
