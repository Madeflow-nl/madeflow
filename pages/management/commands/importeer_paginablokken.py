"""Zet een pagina met blokken neer uit een JSON-beschrijving.

Bedoeld om een bestaande site over te zetten zonder klikwerk in de backoffice:
je beschrijft de pagina één keer en draait dit commando per omgeving.

Idempotent: dezelfde invoer twee keer draaien geeft hetzelfde resultaat. Blokken
worden vervangen, niet opgestapeld, want een halve tweede kopie is erger dan
opnieuw beginnen.

De foto's (``foto`` en, bij het welkomblok, ``portret``) worden gezocht in de map
``beelden`` naast het JSON-bestand, tenzij je met --beeldmap iets anders aanwijst. Zo is
één argument genoeg. ``"startpagina": true`` maakt de pagina de landingspagina (/) van de
bakkerij; de vorige startpagina stopt daarmee.

Gebruik:
    python manage.py importeer_paginablokken --tenant korenschoof \
        --bestand pages/inrichting/voorbeeld-bakkerij.json
    ... --droogloop   toont wat er zou gebeuren en schrijft niets weg
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Tenant
from pages.models import Page, PageSection, PageSectionItem


class Command(BaseCommand):
    help = "Zet een pagina met blokken neer uit een JSON-beschrijving."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--tenant", required=True, help="Slug van de bakkerij.")
        parser.add_argument("--bestand", required=True, help="Pad naar het JSON-bestand.")
        parser.add_argument(
            "--beeldmap",
            default="",
            help=(
                "Map waar de foto's staan. Leeg = de map 'beelden' naast het "
                "JSON-bestand, als die bestaat."
            ),
        )
        parser.add_argument(
            "--droogloop",
            action="store_true",
            help="Toon wat er zou gebeuren, schrijf niets weg.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']!r}.")

        pad = Path(options["bestand"])
        if not pad.exists():
            raise CommandError(f"Bestand niet gevonden: {pad}")
        beschrijving = json.loads(pad.read_text())

        # Zonder --beeldmap: kijk naast het bestand. Zo is één argument genoeg
        # zolang de foto's bij hun beschrijving staan, en dat is hoe ze in de
        # repo zitten.
        if options["beeldmap"]:
            beeldmap: Path | None = Path(options["beeldmap"])
        else:
            naastgelegen = pad.parent / "beelden"
            beeldmap = naastgelegen if naastgelegen.is_dir() else None
        droogloop = options["droogloop"]

        # Fail-closed: de beschrijving noemt foto's maar er is geen map om ze uit
        # te halen. Zonder deze controle staat de pagina er zonder foto's en is
        # niet te zien waarom.
        gevraagde_fotos = [
            blok[veld]
            for blok in beschrijving.get("blokken", [])
            for veld in ("foto", "portret")
            if blok.get(veld)
        ]
        if gevraagde_fotos and beeldmap is None:
            raise CommandError(
                f"Deze beschrijving verwijst naar {len(gevraagde_fotos)} foto's "
                f"({', '.join(gevraagde_fotos)}). Geef --beeldmap op, of haal de "
                "foto-regels uit het bestand."
            )
        if beeldmap is not None and not beeldmap.is_dir():
            raise CommandError(f"Beeldmap niet gevonden: {beeldmap}")

        if droogloop:
            self._toon(beschrijving)
            self.stdout.write(self.style.WARNING("Droogloop: er is niets weggeschreven."))
            return

        with transaction.atomic():
            pagina = self._pagina(tenant, beschrijving)
            aantal = self._blokken(tenant, pagina, beschrijving.get("blokken", []), beeldmap)

        self.stdout.write(
            self.style.SUCCESS(
                f"Pagina '{pagina.title}' (/{pagina.slug}/) klaar met {aantal} blokken."
            )
        )

    def _toon(self, beschrijving: dict[str, Any]) -> None:
        self.stdout.write(f"Pagina: {beschrijving['titel']} (/{beschrijving['slug']}/)")
        if beschrijving.get("startpagina"):
            self.stdout.write("  Wordt de startpagina (/) van deze bakkerij.")
        for blok in beschrijving.get("blokken", []):
            items = blok.get("items", [])
            achtervoegsel = f", {len(items)} items" if items else ""
            self.stdout.write(f"  - {blok['type']}: {blok.get('kop', '(geen kop)')}{achtervoegsel}")

    def _pagina(self, tenant: Tenant, beschrijving: dict[str, Any]) -> Page:
        pagina, _ = Page.objects.get_or_create(
            tenant=tenant,
            slug=beschrijving["slug"],
            defaults={"title": beschrijving["titel"], "page_type": Page.TYPE_CONTENT},
        )
        pagina.title = beschrijving["titel"]
        pagina.meta_description = beschrijving.get("meta_description", "")[:160]
        pagina.show_in_nav = beschrijving.get("in_menu", True)
        pagina.nav_order = beschrijving.get("volgorde", pagina.nav_order)
        pagina.is_active = True
        if beschrijving.get("startpagina"):
            # Eén startpagina per bakkerij: de vorige stopt ermee, zodat / niet
            # willekeurig een van beide toont.
            Page.objects.filter(tenant=tenant, is_landing=True).exclude(pk=pagina.pk).update(
                is_landing=False
            )
            pagina.is_landing = True
        pagina.save()
        return pagina

    def _blokken(
        self,
        tenant: Tenant,
        pagina: Page,
        blokken: list[dict[str, Any]],
        beeldmap: Path | None,
    ) -> int:
        # Vervangen, niet aanvullen: anders staat de pagina er na een tweede run
        # dubbel op.
        PageSection.objects.filter(page=pagina).delete()

        for volgorde, beschrijving in enumerate(blokken, start=1):
            sectie = PageSection(
                tenant=tenant,
                page=pagina,
                section_type=beschrijving["type"],
                order=volgorde,
                kicker=beschrijving.get("kicker", ""),
                heading=beschrijving.get("kop", ""),
                body=beschrijving.get("tekst", ""),
                image_alt=beschrijving.get("foto_alt", ""),
                link_url=beschrijving.get("knop_url", ""),
                link_text=beschrijving.get("knop_tekst", ""),
                ondertekening=beschrijving.get("ondertekening", ""),
            )
            for veld, sleutel in (("image", "foto"), ("portret", "portret")):
                foto = beschrijving.get(sleutel)
                if foto and beeldmap:
                    bron = beeldmap / foto
                    if not bron.exists():
                        raise CommandError(f"Foto niet gevonden: {bron}")
                    with bron.open("rb") as bestand:
                        getattr(sectie, veld).save(foto, File(bestand), save=False)
            sectie.full_clean()
            sectie.save()

            for itemvolgorde, item in enumerate(beschrijving.get("items", []), start=1):
                PageSectionItem.objects.create(
                    tenant=tenant,
                    section=sectie,
                    order=itemvolgorde,
                    title=item["kop"],
                    body=item.get("tekst", ""),
                    link_url=item.get("link_url", ""),
                    link_text=item.get("link_tekst", ""),
                )

        return len(blokken)
