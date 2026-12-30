"""Lees onderzochte herkomst in, per leverancier na akkoord (docs/features/winkelpaginas.md).

Standaard alleen tonen wat er zou veranderen. Schrijven alleen met ``--leverancier`` en
``--apply``, één leverancier per keer.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from core.models import Tenant
from core.services.activity_log import log_activity
from sourcing.services.herkomst_vulling import Plan, VullingFout, laad, maak_plan, pas_toe


class Command(BaseCommand):
    help = "Toon of schrijf (met --apply) leveranciersprofiel, certificaat en productkoppeling"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Tenant-slug")
        parser.add_argument("--bestand", required=True, help="Expliciet gekozen JSON-bestand")
        parser.add_argument("--leverancier", help="Alleen deze leverancier (naam uit het bestand)")
        parser.add_argument("--apply", action="store_true", help="Echt schrijven")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Onbekende tenant {options['tenant']}.")
        pad = Path(options["bestand"])
        if not pad.is_absolute():
            pad = Path(settings.BASE_DIR) / pad
        try:
            regels = laad(pad)
        except VullingFout as fout:
            raise CommandError(f"Niets geschreven: {fout}") from fout
        keuze = options.get("leverancier")
        if keuze:
            regels = [
                r for r in regels if keuze.lower() in (n.lower() for n in r["namen_in_madeflow"])
            ]
            if not regels:
                raise CommandError(f"Leverancier {keuze} staat niet in {pad.name}.")
        if options["apply"] and not keuze:
            raise CommandError("Schrijven kan alleen per leverancier: geef --leverancier mee.")
        if options["apply"] and len(regels) != 1:
            raise CommandError("Schrijven vereist precies één passende regel in het bestand.")
        try:
            for regel in regels:
                if options["apply"]:
                    with transaction.atomic():
                        plan = pas_toe(tenant, regel)
                        log_activity(
                            tenant=tenant,
                            actor=None,
                            action="herkomst_ingelezen",
                            target_type="supplier",
                            target_id=plan.supplier.pk,
                            target_label=plan.supplier.name,
                            changes={"producten": [p.pk for p in plan.producten]},
                        )
                else:
                    plan = maak_plan(tenant, regel)
                self._toon(plan, geschreven=options["apply"])
        except VullingFout as fout:
            raise CommandError(f"Niets geschreven: {fout}") from fout

    def _toon(self, plan: Plan, *, geschreven: bool) -> None:
        kop = "GESCHREVEN" if geschreven else "VOORSTEL (niets geschreven)"
        self.stdout.write(f"\n== {plan.supplier.name}: {kop}")
        if plan.leeg:
            self.stdout.write("   niets te doen")
            return
        for veld, (oud, nieuw) in plan.profiel.items():
            self.stdout.write(f"   {veld}: {oud or '(leeg)'} -> {nieuw}")
        self.stdout.write(f"   feiten ({len(plan.feiten)}):")
        for sleutel, waarde, bron in plan.feiten:
            self.stdout.write(f"     - {sleutel}: {waarde}" + (f" [{bron}]" if bron else ""))
        if plan.certificaat_nieuw:
            c = plan.certificaat_nieuw
            self.stdout.write(
                f"   certificaat: {c['nummer']} geldig {c['geldig_van']} t/m {c['geldig_tot']}"
            )
        for product in plan.producten:
            self.stdout.write(f"   product {product.pk} {product.name} -> {plan.supplier.name}")
        for a in plan.analyses_nieuw:
            waarden = ", ".join(
                f"{w['sleutel']} {w['waarde']}{w.get('eenheid', '')}" for w in a["waarden"]
            )
            self.stdout.write(
                f"   analyse {a['oogstjaar']} {a.get('partij', '')} ({a['product'].name}): {waarden}"
            )
        self.stdout.write("   bestaande publicatiestatus van het profiel blijft behouden")
