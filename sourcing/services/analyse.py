"""Analyses voor de productpagina (docs/features/winkelpaginas.md, "Analyses").

Eén bron voor pagina en markup: ``analyses_voor`` geeft de analyses van een product met hun
waarden, nieuwste eerst. ``zet_analyse`` legt een rapport vast in één transactie.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction

from products.models import Product
from sourcing.models import Supplier
from sourcing.models_analyse import Analyse, AnalyseWaarde


def analyses_voor(product: Product) -> list[dict[str, Any]]:
    """Analyses van dit product, nieuwste eerst, met waarden in volgorde."""
    rijen = (
        Analyse.objects.filter(tenant_id=product.tenant_id, product=product)
        .select_related("supplier")
        .prefetch_related("waarden")
    )
    return [
        {
            "leverancier": a.supplier.publieke_naam,
            "oogstjaar": a.oogstjaar,
            "partij": a.partij,
            "lab": a.lab,
            "rapportdatum": a.rapportdatum,
            "bron_url": a.bron_url,
            "waarden": [
                {"sleutel": w.sleutel, "waarde": w.waarde, "eenheid": w.eenheid}
                for w in a.waarden.all()
            ],
        }
        for a in rijen
    ]


def zet_analyse(
    *,
    supplier: Supplier,
    oogstjaar: int,
    rapportdatum: date,
    waarden: list[dict[str, str]],
    product: Product | None = None,
    partij: str = "",
    lab: str = "",
    bron_url: str = "",
) -> Analyse:
    """Leg een analyse met waarden vast; product en leverancier moeten bij dezelfde tenant horen."""
    # audit: geen gebruikersactie - aangeroepen vanuit het vulcommando of een scherm dat zelf logt
    analyse = Analyse(
        tenant_id=supplier.tenant_id,
        supplier=supplier,
        product=product,
        oogstjaar=oogstjaar,
        partij=partij,
        lab=lab,
        rapportdatum=rapportdatum,
        bron_url=bron_url,
    )
    analyse.full_clean()
    regels = [
        w for w in waarden if str(w.get("sleutel", "")).strip() and str(w.get("waarde", "")).strip()
    ]
    if not regels:
        raise ValidationError({"waarden": "Een analyse zonder waarden heeft geen zin."})
    with transaction.atomic():
        analyse.save()
        AnalyseWaarde.objects.bulk_create(
            AnalyseWaarde(
                analyse=analyse,
                sleutel=str(w["sleutel"]).strip()[:60],
                waarde=str(w["waarde"]).strip()[:40],
                eenheid=str(w.get("eenheid", "")).strip()[:20],
                volgorde=i,
            )
            for i, w in enumerate(regels)
        )
    return analyse
