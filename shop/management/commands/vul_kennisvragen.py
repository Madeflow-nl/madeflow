"""Lees vraagpagina's in uit een JSON-lijst (docs/features/winkelpaginas.md, "Vraagpagina's").

Standaard alleen tonen wat er zou gebeuren; schrijven met ``--apply``. ``--bestand -`` leest van
stdin, zodat een bijgewerkte lijst na een workshop zonder release ingelezen kan worden. Alles of
niets: een fout in één vraag schrijft niets.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from core.models import Tenant
from core.services.activity_log import log_activity
from shop.services.kennisvragen import KennisvraagFout, zet_kennisvraag


def laad(bron: str) -> list[dict[str, Any]]:
    """De vragen uit een bestand of stdin (``-``); een lijst objecten met vraag en antwoord."""
    if bron == "-":
        tekst = sys.stdin.read()
    else:
        pad = Path(bron)
        if not pad.is_absolute():
            pad = Path(settings.BASE_DIR) / pad
        tekst = pad.read_text(encoding="utf-8")
    data = json.loads(tekst)
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise CommandError("Verwacht een JSON-lijst met objecten.")
    return data


class Command(BaseCommand):
    help = "Toon of schrijf (met --apply) de vraagpagina's van een bakkerij"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Tenant-slug")
        parser.add_argument(
            "--bestand",
            required=True,
            help="Pad naar de JSON-lijst van de bakkerij, of - voor stdin",
        )
        parser.add_argument("--apply", action="store_true", help="Echt schrijven")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Onbekende tenant {options['tenant']}.")
        regels = laad(options["bestand"])
        if not options["apply"]:
            for i, r in enumerate(regels, start=1):
                status = "live" if r.get("gepubliceerd") else "concept"
                self.stdout.write(f"{i:>3}. [{status}] {r.get('vraag', '?')}")
            self.stdout.write(f"VOORSTEL: {len(regels)} vragen, niets geschreven.")
            return
        try:
            with transaction.atomic():
                vragen = [
                    zet_kennisvraag(
                        tenant,
                        slug=str(r.get("slug", "")),
                        vraag=str(r.get("vraag", "")),
                        antwoord=str(r.get("antwoord", "")),
                        onderwerp=str(r.get("onderwerp", "")),
                        product_slugs=[str(s) for s in r.get("producten", [])],
                        bron=str(r.get("bron", "")),
                        volgorde=i,
                        gepubliceerd=bool(r.get("gepubliceerd", False)),
                    )
                    for i, r in enumerate(regels)
                ]
        except KennisvraagFout as fout:
            raise CommandError(f"Niets geschreven: {fout}") from fout
        log_activity(
            tenant=tenant,
            actor=None,
            action="kennisvragen_ingelezen",
            target_type="kennisvraag",
            target_id=None,
            target_label=f"{len(vragen)} vragen",
            changes={"slugs": [v.slug for v in vragen]},
        )
        live = sum(v.gepubliceerd for v in vragen)
        self.stdout.write(f"GESCHREVEN: {len(vragen)} vragen, {live} live.")
