"""De extra's van een eerdere matrix-dag kopiëren naar een andere dag.

Met voorbeeld: de bakker ziet vooraf per product wat er gebeurt (nieuw,
overschreven met oud -> nieuw, gelijk als het doel al dezelfde extra heeft, of
overgeslagen omdat het product gearchiveerd is) en voert pas daarna uit. Uitvoeren overschrijft per product, telt niet op.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from django.db import transaction

from core.services.activity_log import log_activity
from production.dataclasses import CopyRegel, CopyResult
from production.models import StockProduction

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def copy_stock_production(
    tenant: Tenant,
    source_date: date,
    target_date: date,
    dry_run: bool = True,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> CopyResult:
    """Kopieer de extra's van *source_date* naar *target_date* (matrix-dagen).

    Contract:
    * Bron gelijk aan doel: ``ValueError`` (fail-closed vangnet achter de Form).
    * Alleen rijen van *tenant* met een product van *tenant*; gearchiveerde
      producten worden overgeslagen en gemeld.
    * Een bestaande extra op het doel wordt overschreven, niet opgeteld.
    * ``dry_run`` (standaard) schrijft niets en logt niets; uitvoeren schrijft
      atomair en logt een keer ``stock_copied``.
    * ``regels`` staan op productnaam; lege bron geeft een lege ``CopyResult``.
    """
    if source_date == target_date:
        raise ValueError("Bron en doel zijn dezelfde dag.")
    bron = list(
        StockProduction.objects.for_tenant(tenant)
        .filter(production_date=source_date, product__tenant=tenant)
        .select_related("product")
        .order_by("product__name")
    )
    if not bron:
        return CopyResult()
    op_doel = dict(
        StockProduction.objects.for_tenant(tenant)
        .filter(production_date=target_date, product_id__in=[rij.product_id for rij in bron])
        .values_list("product_id", "quantity")
    )
    regels = [_regel(rij, op_doel.get(rij.product_id)) for rij in bron]
    result = CopyResult(
        copied=sum(r.status == "nieuw" for r in regels),
        overwritten=sum(r.status == "overschreven" for r in regels),
        skipped_archived=sum(r.status == "overgeslagen" for r in regels),
        unchanged=sum(r.status == "gelijk" for r in regels),
        regels=regels,
    )
    if not dry_run:
        with transaction.atomic():
            _schrijf_kopie(tenant, bron, target_date)
            log_activity(
                tenant=tenant,
                actor=actor,
                action="stock_copied",
                target_type="production_day",
                target_label=f"{source_date.isoformat()} -> {target_date.isoformat()}",
                changes={
                    "nieuw": result.copied,
                    "overschreven": result.overwritten,
                    "overgeslagen": result.skipped_archived,
                    "gelijk": result.unchanged,
                },
                request=request,
            )
    return result


def _regel(rij: StockProduction, oud: int | None) -> CopyRegel:
    """Wat kopiëren met deze bronrij doet."""
    if rij.product.is_archived:
        status = "overgeslagen"
    elif oud is None:
        status = "nieuw"
    elif oud == rij.quantity:
        status = "gelijk"
    else:
        status = "overschreven"
    return CopyRegel(
        product_id=rij.product_id, naam=rij.product.name, status=status, nieuw=rij.quantity, oud=oud
    )


def _schrijf_kopie(tenant: Tenant, bron: list[StockProduction], target_date: date) -> None:
    """Schrijf de niet-gearchiveerde bronrijen naar het doel (overschrijven)."""
    # audit: geen gebruikersactie - interne stap van copy_stock_production, die logt.
    for rij in bron:
        if rij.product.is_archived:
            continue
        StockProduction.objects.update_or_create(
            tenant=tenant,
            product=rij.product,
            production_date=target_date,
            defaults={"quantity": rij.quantity, "note": rij.note},
        )
