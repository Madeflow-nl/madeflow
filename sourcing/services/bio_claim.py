"""Mag een product als biologisch getoond worden? (docs/features/winkelpaginas.md, "Keuring").

Een bio-claim op de openbare pagina, in de markup en in de feed mag alleen als:

* het product op ``biologisch`` staat,
* het gekoppeld is aan een leverancier met een certificaat dat vandaag geldig is,
* en de bakkerij zelf een certificaat heeft dat vandaag geldig is.

Fail-closed: twijfel, ontbrekende gegevens of een fout betekenen geen claim.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from django.db.models import Q
from django.utils import timezone

from sourcing.models_certificaat import BioCertificaat

logger = logging.getLogger(__name__)


def geldig_certificaat(tenant_id: int, supplier_id: int | None, op: date) -> BioCertificaat | None:
    """Het certificaat dat op ``op`` geldt, met de langste looptijd; None als er geen is.

    ``supplier_id`` None = het certificaat van de bakkerij zelf.
    """
    qs = BioCertificaat.objects.filter(tenant_id=tenant_id, geldig_van__lte=op, geldig_tot__gte=op)
    if supplier_id is None:
        qs = qs.filter(supplier__isnull=True)
    else:
        qs = qs.filter(supplier_id=supplier_id, supplier__tenant_id=tenant_id)
    return qs.order_by("-geldig_tot").first()


def bio_claim_toegestaan(product: Any, op: date | None = None) -> bool:
    """True als het product op ``op`` (standaard vandaag) als biologisch getoond mag worden."""
    try:
        if not getattr(product, "biologisch", False):
            return False
        supplier_id = getattr(product, "supplier_id", None)
        if supplier_id is None:
            return False
        dag = op or timezone.localdate()
        tenant_id = product.tenant_id
        if geldig_certificaat(tenant_id, supplier_id, dag) is None:
            return False
        return geldig_certificaat(tenant_id, None, dag) is not None
    except Exception:
        logger.exception(
            "bio_claim_toegestaan faalde voor product %s", getattr(product, "pk", None)
        )
        return False


def bio_houders(tenant_id: int, op: date | None = None) -> set[int | None]:
    """Wie op ``op`` (standaard vandaag) een geldig certificaat heeft, in één query.

    ``None`` in de set = de bakkerij zelf, de rest zijn leverancier-id's. Zonder eigen geldig
    certificaat is de set leeg: dan mag geen enkel product van deze bakkerij bio heten.
    """
    dag = op or timezone.localdate()
    houders = set(
        BioCertificaat.objects.filter(
            Q(supplier__isnull=True) | Q(supplier__tenant_id=tenant_id),
            tenant_id=tenant_id,
            geldig_van__lte=dag,
            geldig_tot__gte=dag,
        ).values_list("supplier_id", flat=True)
    )
    return houders if None in houders else set()


def mag_bio_heten(product: Any, houders: set[int | None]) -> bool:
    """Zelfde regel als de productpagina: biologisch, eigen certificaat, en de leverancier
    gecertificeerd of geen leverancier (eigen product onder het eigen certificaat)."""
    if not getattr(product, "biologisch", False) or None not in houders:
        return False
    supplier_id = getattr(product, "supplier_id", None)
    return supplier_id is None or supplier_id in houders


def bio_producten(tenant_id: int, producten: Any, op: date | None = None) -> list[Any]:
    """De producten die op ``op`` als biologisch getoond mogen worden (titels van overzichts-
    en kennispagina's). Fail-closed: een fout geeft een lege lijst."""
    try:
        houders = bio_houders(tenant_id, op)
        if not houders:
            return []
        return [p for p in producten if p.tenant_id == tenant_id and mag_bio_heten(p, houders)]
    except Exception:
        logger.exception("bio_producten faalde voor tenant %s", tenant_id)
        return []
