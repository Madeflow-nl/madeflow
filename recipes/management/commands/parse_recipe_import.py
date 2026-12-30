"""Detached worker: parse een geupload RecipeImport-bestand naar recepten.

Usage:
    python manage.py parse_recipe_import <import_id>

Draait ingest -> parse (Claude) -> match en schrijft het resultaat in `raw_parse`
+ status=review. Fail-closed: een onleesbaar bestand of een ontbrekende API-key
zet de import op status=error met een nette boodschap. Idempotent (herdraaibaar).
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from recipes.models_import import RecipeImport, RecipeImportStatus
from recipes.services.recipe_import.ingest import IngestError, ingest
from recipes.services.recipe_import.match import EnrichedResult, enrich, group_soakers
from recipes.services.recipe_import.parse import parse
from recipes.services.recipe_import.schema import ParseError, ParseResult


def _build_raw_parse(parse_result: ParseResult, enriched: EnrichedResult) -> dict[str, Any]:
    """Serialiseer parse + verrijking naar JSON voor het staging-record."""
    return {
        "recipes": [asdict(recipe) for recipe in parse_result.recipes],
        "components": [asdict(recipe) for recipe in parse_result.components],
        "children": [asdict(child) for child in enriched.children],
        "classifications": enriched.classifications,
        "flags": [asdict(flag) for flag in enriched.flags],
    }


class Command(BaseCommand):
    help = "Parse een geupload RecipeImport-bestand (ingest -> parse -> match)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("import_id", type=int)

    def handle(self, *args: Any, **options: Any) -> None:
        import_id: int = options["import_id"]
        # tenant-unscoped: dit is het superuser cross-tenant import-tool.
        recipe_import = RecipeImport.objects.filter(pk=import_id).first()
        if recipe_import is None:
            raise CommandError(f"RecipeImport {import_id} niet gevonden.")

        recipe_import.status = RecipeImportStatus.PARSING
        recipe_import.save(
            update_fields=["status"]
        )  # audit: geen gebruikersactie - achtergrond-worker
        try:
            # Deterministische vangnet onder de prompt: groepeer expliciet "(soaker)"-
            # gelabelde rijen tot één Soaker-component voordat we verrijken/serialiseren.
            parse_result = group_soakers(parse(ingest(recipe_import)))
            enriched = enrich(parse_result)
        except (IngestError, ParseError) as exc:
            recipe_import.status = RecipeImportStatus.ERROR
            recipe_import.error_message = str(exc)
            recipe_import.save(
                update_fields=["status", "error_message"]
            )  # audit: achtergrond-worker
            self.stdout.write(f"Import {import_id} mislukt: {exc}")
            return

        recipe_import.raw_parse = _build_raw_parse(parse_result, enriched)
        recipe_import.status = RecipeImportStatus.REVIEW
        recipe_import.save(update_fields=["raw_parse", "status"])  # audit: achtergrond-worker
        self.stdout.write(f"Import {import_id} klaar: {len(parse_result.recipes)} recepten.")
