"""Bereidingsoverzicht v2, de orchestrator.

Draait de pijplijn (productiecontext, recepten, bereiding, families,
dagkaartcontext) en laat het werkvel er een liggende PDF van maken: alles op
zo weinig mogelijk vellen, zo groot mogelijk gezet. Exporteerbaar entry point
voor de view.
"""

from __future__ import annotations

from datetime import date

from core.models import Tenant
from production.dataclasses import ProductionContext
from production.pdfs.bereiding_v2_werkvel import generate_werkvel_pdf
from production.recipe_integration import enrich_context_with_recipes
from production.services.dagkaart_context import build_dagkaart_context
from production.services.family_grouping import group_families
from production.services.preparation import (
    build_preparation_context,
    compute_product_calculation_bundle,
)


def generate_bereidingsoverzicht_pdf(
    production_ctx: ProductionContext,
    tenant: Tenant,
    *,
    date_from: date,
    date_to: date,
) -> bytes:
    """Bouw het werkvel: één liggend vel per periode, zo weinig mogelijk vellen.

    Roept `calculate()` per product maar ÉÉN keer aan (gedeeld via
    `compute_product_calc_results`).
    """
    calculation_bundle = compute_product_calculation_bundle(production_ctx)
    enrich_context_with_recipes(production_ctx, tenant, precomputed=calculation_bundle.results)
    prep_ctx = build_preparation_context(
        production_ctx,
        date_from,
        date_to,
        tenant.name,
        calculation_bundle=calculation_bundle,
    )
    families = group_families(prep_ctx, tenant)
    dag_ctx = build_dagkaart_context(production_ctx, prep_ctx, families, tenant)

    return generate_werkvel_pdf(dag_ctx, families, tenant).pdf
