"""Lees artikelen voor de kennisrubriek in uit een JSON-lijst (docs/features/winkelpaginas.md, "Artikelen").

Standaard alleen tonen wat er zou veranderen (nieuw, gewijzigd of gelijk); schrijven met
``--apply``. ``--bestand -`` leest van stdin. Alles of niets: een fout in één artikel schrijft
niets. Bijwerken gaat op slug, dus twee keer inlezen geeft geen dubbele artikelen.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from core.models import Tenant
from core.services.activity_log import log_activity
from shop.management.commands.vul_kennisvragen import laad
from shop.models import KennisArtikel
from shop.services.kennisartikelen import KennisartikelFout, zet_kennisartikel

VELDEN = ("titel", "beschrijving", "tekst", "onderwerp", "knoppen", "gepubliceerd")


def _velden(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "slug": str(r.get("slug", "")),
        "titel": str(r.get("titel", "")),
        "beschrijving": str(r.get("beschrijving", "")),
        "tekst": str(r.get("tekst", "")),
        "onderwerp": str(r.get("onderwerp", "")),
        "knoppen": list(r.get("knoppen", [])),
        "gepubliceerd": bool(r.get("gepubliceerd", False)),
    }


def verschil(tenant: Tenant, r: dict[str, Any]) -> str:
    """'nieuw', 'gelijk' of 'gewijzigd: <velden>' voor de droogloop."""
    v = _velden(r)
    bestaand = KennisArtikel.objects.for_tenant(tenant).filter(slug=v["slug"]).first()
    if bestaand is None:
        return "nieuw"
    anders = [
        veld
        for veld in VELDEN
        if (v[veld].strip() if isinstance(v[veld], str) else v[veld]) != getattr(bestaand, veld)
    ]
    return f"gewijzigd: {', '.join(anders)}" if anders else "gelijk"


class Command(BaseCommand):
    help = "Toon of schrijf (met --apply) de artikelen in de kennisrubriek van een bakkerij"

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
        if not all(str(r.get("slug", "")) for r in regels):
            raise CommandError("Elk artikel heeft een vaste slug nodig.")
        if not options["apply"]:
            for r in regels:
                status = "live" if r.get("gepubliceerd") else "concept"
                self.stdout.write(f"[{status}] {r.get('slug')}: {verschil(tenant, r)}")
            self.stdout.write(f"VOORSTEL: {len(regels)} artikelen, niets geschreven.")
            return
        try:
            with transaction.atomic():
                artikelen = [
                    zet_kennisartikel(tenant, **_velden(r), volgorde=i)
                    for i, r in enumerate(regels)
                ]
        except KennisartikelFout as fout:
            raise CommandError(f"Niets geschreven: {fout}") from fout
        log_activity(
            tenant=tenant,
            actor=None,
            action="kennisartikelen_ingelezen",
            target_type="kennisartikel",
            target_id=None,
            target_label=f"{len(artikelen)} artikelen",
            changes={"slugs": [a.slug for a in artikelen]},
        )
        live = sum(a.gepubliceerd for a in artikelen)
        self.stdout.write(f"GESCHREVEN: {len(artikelen)} artikelen, {live} live.")
