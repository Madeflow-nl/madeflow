"""Koppel recepten aan hun producten uit een vastgelegd voorstel (docs/features/winkelpaginas.md).

Standaard alleen tonen wat er zou veranderen; schrijven met ``--apply``. Een id dat niet bij
de tenant hoort, stopt alles voordat er iets geschreven is.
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
from products.models import Product
from products.services.receptimport import laad_receptkoppelingen
from products.services.receptkoppeling import zet_receptproducten


class Command(BaseCommand):
    help = "Toon of schrijf (met --apply) welke producten in welk recept zitten"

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
        alle = Product.objects.for_tenant(tenant)
        namen = dict(alle.values_list("pk", "name"))
        try:
            with transaction.atomic():
                for recept, regel in laad_receptkoppelingen(tenant, pad):
                    nu = set(recept.producten_in_recept.values_list("pk", flat=True))
                    nieuw = set(regel["producten"])
                    erbij = sorted(nieuw - nu)
                    eraf = sorted(nu - nieuw)
                    self.stdout.write(f"\n== {recept.name}")
                    for pk in erbij:
                        self.stdout.write(f"   + {pk} {namen.get(pk, '(niet bij deze bakkerij)')}")
                    for pk in eraf:
                        self.stdout.write(f"   - {pk} {namen.get(pk, '')}")
                    if not erbij and not eraf:
                        self.stdout.write("   niets te doen")
                    if options["apply"] and (erbij or eraf):
                        zet_receptproducten(recept, sorted(nieuw))
                        log_activity(
                            tenant=tenant,
                            actor=None,
                            action="receptkoppeling_ingelezen",
                            target_type="product",
                            target_id=recept.pk,
                            target_label=recept.name,
                            changes={"erbij": erbij, "eraf": eraf},
                        )
        except ValidationError as fout:
            raise CommandError(f"Niets geschreven: {'; '.join(fout.messages)}") from fout
        if not options["apply"]:
            self.stdout.write("\nVOORSTEL: niets geschreven. Draai met --apply om te koppelen.")
