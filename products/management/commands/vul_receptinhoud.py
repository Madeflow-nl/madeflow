"""Vul de receptinhoud uit de receptbladen (docs/features/winkelpaginas.md, "Recepten").

Standaard alleen tonen wat er zou veranderen; schrijven met ``--apply``. Een id dat niet bij
de tenant hoort of een recept met een verkeerde vorm stopt alles voordat er iets geschreven is.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from core.models import Tenant
from core.services.activity_log import log_activity
from products.services.receptimport import laad_receptinhoud
from products.services.receptinhoud import zet_receptinhoud


class Command(BaseCommand):
    help = "Toon of schrijf (met --apply) opbrengst, ingrediënten en stappen per recept"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Tenant-slug")
        parser.add_argument("--bestand", required=True, help="Expliciet gekozen JSON-bestand")
        parser.add_argument("--apply", action="store_true", help="Echt schrijven")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Onbekende tenant {options['tenant']}.")
        pad = Path(options["bestand"])
        if not pad.is_absolute():
            pad = Path(settings.BASE_DIR) / pad
        try:
            with transaction.atomic():
                for recept, regel in laad_receptinhoud(tenant, pad):
                    inhoud = regel["recept"]
                    secties = inhoud.get("secties", [])
                    stappen = sum(len(s["stappen"]) for s in secties)
                    status = "gelijk" if recept.recept_inhoud == inhoud else "nieuw of anders"
                    self.stdout.write(
                        f"== {recept.name}: {len(secties)} secties, "
                        f"{stappen} stappen ({status})"
                    )
                    if options["apply"] and status != "gelijk":
                        zet_receptinhoud(recept, inhoud)
                        log_activity(
                            tenant=tenant,
                            actor=None,
                            action="receptinhoud_ingelezen",
                            target_type="product",
                            target_id=recept.pk,
                            target_label=recept.name,
                            changes={"bron": regel.get("bron", ""), "stappen": stappen},
                        )
        except ValidationError as fout:
            raise CommandError(f"Niets geschreven: {'; '.join(fout.messages)}") from fout
        if not options["apply"]:
            self.stdout.write("\nVOORSTEL: niets geschreven. Draai met --apply om te vullen.")
