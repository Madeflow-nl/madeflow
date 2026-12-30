"""Voorbereide vertalingen van eigen inhoud importeren, standaard als dry-run (COMMIT_40).

Gebruik::

    manage.py import_translations --tenant <slug> --actor <gebruikersnaam> --manifest pad.json
    manage.py import_translations ... --apply --checksum <sha256 uit de dry-run>

Manifest (JSON): ``{"tenant": "<slug>", "items": [{"kind", "object_id", "field",
"language", "source_hash", "translation_version", "text"}]}``. De tenant in het manifest
moet gelijk zijn aan ``--tenant``; geen wildcard. Apply vereist de checksum van precies
dit bestand, zodat er niets anders wordt toegepast dan wat de dry-run liet zien; de
bronversie per item (``source_hash``) wordt in de transactie opnieuw gecontroleerd. Alle
domeinen gaan samen in één transactie. De uitvoer noemt soort, ID, veld, taal en besluit,
nooit de tekst. Zie docs/features/meertaligheid.md.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError, CommandParser

from branding.services.translation_import import BRANDING_ADAPTERS
from core.models import Tenant
from core.services.translation_import import (
    TranslationImportError,
    TranslationImportItem,
    apply_translations,
)
from notifications.services.translation_import import MAIL_ADAPTERS
from pages.translation_import import PAGE_ADAPTERS
from products.services.translation_import import PRODUCT_ADAPTERS
from shop.services.translation_import import SHOP_ADAPTERS

ADAPTERS = {
    **PRODUCT_ADAPTERS,
    **PAGE_ADAPTERS,
    **SHOP_ADAPTERS,
    **BRANDING_ADAPTERS,
    **MAIL_ADAPTERS,
}
ITEM_FIELDS = {
    "kind": str,
    "object_id": int,
    "field": str,
    "language": str,
    "source_hash": str,
    "translation_version": int,
    "text": str,
}


def parse_manifest(raw: bytes, tenant_slug: str) -> list[TranslationImportItem]:
    """Strikt manifest lezen; elke afwijking stopt met de positie, nooit met de tekst."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CommandError("Manifest is geen geldige UTF-8 JSON.") from exc
    if not isinstance(data, dict) or set(data) != {"tenant", "items"}:
        raise CommandError("Manifest moet precies 'tenant' en 'items' bevatten.")
    if data["tenant"] != tenant_slug:
        raise CommandError("Tenant in het manifest wijkt af van --tenant.")
    if not isinstance(data["items"], list) or not data["items"]:
        raise CommandError("Manifest heeft geen items.")
    items = []
    for index, row in enumerate(data["items"]):
        if not isinstance(row, dict) or set(row) != set(ITEM_FIELDS):
            raise CommandError(f"Item {index} heeft niet precies de verwachte velden.")
        for name, expected in ITEM_FIELDS.items():
            if type(row[name]) is not expected:
                raise CommandError(f"Item {index}: veld '{name}' heeft het verkeerde type.")
        items.append(TranslationImportItem(**row))
    return items


class Command(BaseCommand):
    help = "Voorbereide vertalingen importeren; standaard dry-run, apply met checksum."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Exacte tenant-slug.")
        parser.add_argument("--actor", required=True, help="Gebruikersnaam die importeert.")
        parser.add_argument("--manifest", required=True, help="Pad naar het JSON-manifest.")
        parser.add_argument("--apply", action="store_true", help="Echt schrijven.")
        parser.add_argument("--checksum", default="", help="SHA-256 uit de dry-run.")

    def handle(self, *args: Any, **options: Any) -> None:
        # audit: per geschreven vertaling in apply_translations (content_vertaling_toegepast).
        raw = Path(options["manifest"]).read_bytes()
        checksum = hashlib.sha256(raw).hexdigest()
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError("Onbekende tenant.")
        actor = User.objects.filter(username=options["actor"]).first()
        items = parse_manifest(raw, tenant.slug)
        if options["apply"] and options["checksum"] != checksum:
            raise CommandError(
                "Checksum ontbreekt of hoort niet bij dit manifest; draai eerst dry-run."
            )
        try:
            result = apply_translations(
                tenant=tenant,
                actor=actor,
                items=items,
                adapters=ADAPTERS,
                dry_run=not options["apply"],
            )
        except TranslationImportError as exc:
            raise CommandError(f"Import geweigerd: {exc}; niets geschreven.") from exc
        mode = "dry-run" if result.dry_run else "apply"
        self.stdout.write(f"{mode} tenant={tenant.slug} checksum={checksum}")
        for item, decision in zip(items, result.decisions, strict=True):
            self.stdout.write(
                f"{item.kind}:{item.object_id} {item.field} {item.language} -> {decision}"
            )
        self.stdout.write(
            f"created={result.created} updated={result.updated} unchanged={result.unchanged}"
        )
