"""Zelfstandige fictieve demodata zonder legacybronnen of provideracties."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.services.fictieve_demo import FictieveDemoError, seed_fictieve_demo


class Command(BaseCommand):
    help = "Vul een lege lokale demo-tenant met fictieve voorbeeldgegevens."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.allow_abbrev = False
        parser.add_argument("--tenant-id", type=int, required=True)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args: object, **options: Any) -> None:
        try:
            result = seed_fictieve_demo(options["tenant_id"], dry_run=options["dry_run"])
        except FictieveDemoError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(result)
