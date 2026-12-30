"""Eenmalige seed van historische WooCommerce-vraag (op afhaaldatum) in forecasting_demand.

Leest de geexporteerde afhaal-CSV (afhaaldatum + product + aantal), aggregeert per
(afhaaldatum, product) en zet de rijen als ``segment=onbekend, source=woocommerce_import``
in het demand-model. WooCommerce splitst bewust NIET op segment: het bedrijf-veld
onderschat B2B (zie PLAN_VRAAGVOORSPELLER), dus elke rij is ``onbekend``.

De optionele segment-CSV wordt alleen als diagnostiek gebruikt: hij logt hoeveel orders
een bedrijf-veld ingevuld hadden (bevestigt de onbekend-beslissing), maar stuurt het
segment nooit.

Idempotent: bestaande woocommerce_import-rijen voor de tenant worden gewist en herbouwd.
CSV's zijn klantdata en worden NIET in de repo gecommit.
"""

from __future__ import annotations

import csv
import logging
from collections import defaultdict
from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from core.models import Tenant
from core.services.activity_log import log_activity
from forecasting.models import Demand
from products.models.product import Product

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Seed historische WooCommerce-vraag (op afhaaldatum) in forecasting_demand"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Tenant-slug")
        parser.add_argument("--afhaal-csv", type=str, required=True, help="Pad naar de afhaal-CSV")
        parser.add_argument(
            "--segment-csv",
            type=str,
            default=None,
            help="Optioneel: segment-CSV, alleen voor diagnostiek (bedrijf-invulgraad)",
        )
        parser.add_argument("--dry-run", action="store_true", help="Bereken en log, schrijf niets")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = self._resolve_tenant(options["tenant"])
        dry_run: bool = options["dry_run"]

        aggregated, overgeslagen = _lees_afhaal_csv(options["afhaal_csv"])
        rows, matched_qty, totaal_qty = _bouw_demand_rows(tenant, aggregated)

        match_pct = (100.0 * matched_qty / totaal_qty) if totaal_qty else 0.0
        self.stdout.write(
            f"{tenant.slug}: {len(rows)} demand-rijen, {totaal_qty} stuks, "
            f"productmatch {match_pct:.1f}%, {overgeslagen} regels overgeslagen (geen afhaaldatum)"
        )
        if options["segment_csv"]:
            self._log_segment_diagnostiek(options["segment_csv"])

        if dry_run:
            self.stdout.write("[DRY RUN] niets geschreven")
            return

        with transaction.atomic():
            Demand.objects.filter(tenant=tenant, source=Demand.Source.WOOCOMMERCE_IMPORT).delete()
            Demand.objects.bulk_create(rows)

        log_activity(
            tenant=tenant,
            actor=None,
            action="forecasting_seed_woocommerce",
            target_type="forecasting_demand",
            target_label=f"{tenant.slug}: {len(rows)} rijen",
            changes={
                "rijen": len(rows),
                "stuks": totaal_qty,
                "match_pct": round(match_pct, 1),
                "overgeslagen": overgeslagen,
            },
        )
        self.stdout.write(f"Geseed: {len(rows)} rijen voor {tenant.slug}")

    def _resolve_tenant(self, slug: str) -> Tenant:
        try:
            return Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist as exc:
            raise CommandError(f"Onbekende tenant-slug: {slug}") from exc

    def _log_segment_diagnostiek(self, pad: str) -> None:
        totaal, met_bedrijf = _tel_bedrijf_invulgraad(pad)
        pct = (100.0 * met_bedrijf / totaal) if totaal else 0.0
        self.stdout.write(
            f"Diagnostiek: {met_bedrijf}/{totaal} orders met bedrijf-veld ({pct:.1f}%); "
            f"segment blijft onbekend (te vervuild om op te splitsen)"
        )


def _lees_afhaal_csv(pad: str) -> tuple[dict[tuple[date, str], int], int]:
    """Aggregeer de afhaal-CSV per (afhaaldatum, productnaam). Retourneert (agg, overgeslagen)."""
    aggregated: dict[tuple[date, str], int] = defaultdict(int)
    overgeslagen = 0
    with open(pad, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            afhaaldatum = _parse_datum(row.get("afhaaldatum", ""))
            naam = (row.get("Item naam") or "").strip()
            aantal = _parse_int(row.get("Aantal", ""))
            if afhaaldatum is None or not naam or aantal is None:
                overgeslagen += 1
                continue
            aggregated[(afhaaldatum, naam)] += aantal
    return aggregated, overgeslagen


def _bouw_demand_rows(
    tenant: Tenant, aggregated: dict[tuple[date, str], int]
) -> tuple[list[Demand], int, int]:
    """Zet de (datum, naam)-aggregatie om in Demand-rijen met productmatch.

    Retourneert (rijen, matched_qty, totaal_qty). Matched betekent: gekoppeld aan een
    catalogusproduct via naam of sku; anders product=NULL met de naam als tekst-fallback.
    """
    producten = Product.objects.filter(tenant=tenant)
    op_naam = {p.name.lower(): p for p in producten}
    op_sku = {p.sku: p for p in producten if p.sku}

    # Her-aggregeer op de echte unieke sleutel (datum, product, product_naam) zodat twee
    # namen die op hetzelfde product matchen niet botsen op de unique constraint.
    per_sleutel: dict[tuple[date, int | None, str], int] = defaultdict(int)
    matched_qty = 0
    totaal_qty = 0
    for (afhaaldatum, naam), qty in aggregated.items():
        totaal_qty += qty
        product = op_naam.get(naam.lower()) or op_sku.get(naam)
        if product is not None:
            matched_qty += qty
            per_sleutel[(afhaaldatum, product.pk, "")] += qty
        else:
            per_sleutel[(afhaaldatum, None, naam)] += qty

    rows = [
        Demand(
            tenant=tenant,
            date=afhaaldatum,
            segment=Demand.Segment.ONBEKEND,
            product_id=product_id,
            product_naam=product_naam,
            qty=qty,
            source=Demand.Source.WOOCOMMERCE_IMPORT,
        )
        for (afhaaldatum, product_id, product_naam), qty in per_sleutel.items()
    ]
    return rows, matched_qty, totaal_qty


def _tel_bedrijf_invulgraad(pad: str) -> tuple[int, int]:
    """Tel (totaal orders, orders met bedrijf-veld) in de segment-CSV. Diagnostiek."""
    totaal = 0
    met_bedrijf = 0
    with open(pad, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            totaal += 1
            if (row.get("Bedrijf (facturering)") or "").strip():
                met_bedrijf += 1
    return totaal, met_bedrijf


def _parse_datum(waarde: str) -> date | None:
    try:
        return date.fromisoformat((waarde or "").strip())
    except ValueError:
        return None


def _parse_int(waarde: str) -> int | None:
    try:
        return int((waarde or "").strip())
    except ValueError:
        return None
