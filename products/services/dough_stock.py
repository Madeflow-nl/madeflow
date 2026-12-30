"""De extra-rij uit de productiematrix als verbruik van de deegpot.

De bakker vult in de matrix per dag een "extra" in: winkelvoorraad die naast de
bestellingen gebakken wordt (``StockProduction``). Dat deeg komt uit dezelfde
pot, dus de pot moet het meetellen; deed hij dat niet, dan belooft de webshop
broden waarvan het deeg al vergeven is.

**Datum-vertaling.** ``StockProduction.production_date`` is de MATRIX-dag, en
die is afhaaldag min ``production_lead_days`` (spiegel van
``orders/services/order_create.py::_determine_production_date``). De pot rekent
per afhaaldag en wijst het verbruik daarna via ``vrije_grammen`` aan een bak
toe. Deze module vertaalt daarom terug: de extra van matrix-dag D geldt als
verbruik op afhaaldag D + leverdagen. Bij nul leverdagen is dat dezelfde dag.

**Dezelfde tabel, twee betekenissen.** Voor een artikel met een voorraad-muur
(``stock_layer.houdt_voorraad_muur``: bakkerij-vlag plus product-opt-in) is een
``StockProduction``-rij geen extra bak maar de vulling van de voorraadpot, waar
ook de kassa uit put, en die pot is al een eigen cap-laag. Zulke rijen tellen
hier daarom niet: ze zouden de pot dichtknijpen voor deeg dat de plank al
begrenst. Dat geldt tot en met de varianten, want de opt-in leeft op de root
terwijl de matrix elke variant als eigen rij toont. Voor alle andere producten
is de rij wel de extra-bak van die dag.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from django.db.models import Q, Sum

from production.models import StockProduction
from products.services import leescache

if TYPE_CHECKING:
    from collections.abc import Sequence

    from django.db.models import QuerySet

    from core.models import Tenant


def stock_pieces_per_pickup_date(
    tenant: Tenant,
    product_ids: Sequence[int],
    pickup_dates: Sequence[datetime.date],
) -> dict[tuple[int, datetime.date], int]:
    """Extra stuks per (product, afhaaldag) voor deze tenant, in een query.

    Waarheids-contract: de sleutel is de AFHAALdag, niet de matrix-dag; de
    vertaling is matrix-dag + ``tenant.production_lead_days``. Alleen dagen uit
    *pickup_dates* en producten uit *product_ids* komen terug; combinaties
    zonder extra ontbreken in de uitkomst, er staat nooit een nul. Artikelen met
    een voorraad-muur vallen eruit (zie de moduledocstring). Lege invoer kost
    geen query.
    """
    # audit: geen gebruikersactie - een leesfunctie voor de plafond-engine.
    if not product_ids or not pickup_dates:
        return {}
    cache = leescache.actief()
    if cache is not None and cache.dekt(tenant, pickup_dates):
        dagen = set(pickup_dates)
        return {
            (pk, dag): aantal
            for pk, per_dag in cache.extra_stuks(product_ids).items()
            for dag, aantal in per_dag.items()
            if dag in dagen
        }

    def _laad() -> dict[tuple[int, datetime.date], int]:
        lead = datetime.timedelta(days=tenant.production_lead_days)
        matrix_dag_voor = {dag - lead: dag for dag in pickup_dates}
        rijen = _extra_bak_rijen(tenant).filter(
            product_id__in=product_ids, production_date__in=matrix_dag_voor
        )
        return _per_product_afhaaldag(rijen, lead)

    # Buiten het venster (de historie van de potverdeling): onthouden op de vraag zelf.
    return leescache.onthouden(
        ("extra_op", tenant.pk, tuple(sorted(product_ids)), tuple(sorted(pickup_dates))), _laad
    )


def stock_pieces_per_pickup_date_in_range(
    tenant: Tenant,
    product_ids: Sequence[int],
    start: datetime.date,
    end: datetime.date,
) -> dict[tuple[int, datetime.date], int]:
    """Als ``stock_pieces_per_pickup_date``, voor elke afhaaldag in ``[start, end]``.

    Voor de week- en periodelaag: een periode kan lang zijn, dus geen datumlijst
    maar een bereik op de matrix-dag (``[start, end]`` min de leverdagen). Zelfde
    contract: sleutel = afhaaldag, geen nullen, voorraad-muur eruit, een query.
    """
    # audit: geen gebruikersactie - een leesfunctie voor de plafond-engine.
    if not product_ids or start > end:
        return {}
    cache = leescache.actief()
    if cache is not None and cache.dekt(tenant, (start, end)):
        return {
            (pk, dag): aantal
            for pk, per_dag in cache.extra_stuks(product_ids).items()
            for dag, aantal in per_dag.items()
            if start <= dag <= end
        }

    def _laad() -> dict[tuple[int, datetime.date], int]:
        lead = datetime.timedelta(days=tenant.production_lead_days)
        rijen = _extra_bak_rijen(tenant).filter(
            product_id__in=product_ids, production_date__range=(start - lead, end - lead)
        )
        return _per_product_afhaaldag(rijen, lead)

    return leescache.onthouden(
        ("extra_bereik", tenant.pk, tuple(sorted(product_ids)), start, end), _laad
    )


def _extra_bak_rijen(tenant: Tenant) -> QuerySet[StockProduction]:
    """De ``StockProduction``-rijen van *tenant* die een extra bak zijn.

    Een plek voor de voorraad-muur-uitsluiting, zodat de datumlijst- en de
    bereik-variant niet uit elkaar kunnen lopen.
    """
    rijen: QuerySet[StockProduction] = StockProduction.objects.for_tenant(tenant)
    if getattr(tenant, "voorraad_actief", False):
        # Plank-inleg is geen extra bak: de voorraadlaag begrenst dat artikel al.
        # Ook op de VARIANT-rijen: de vlag staat altijd op de root (het schrijfpad
        # zet hem daar, `products/services/stock_write.py`), terwijl de matrix een
        # variant als eigen rij toont en de voorraadpot per familie rekent.
        rijen = rijen.exclude(
            Q(product__houd_voorraad=True) | Q(product__parent__houd_voorraad=True)
        )
    return rijen


def _per_product_afhaaldag(
    rijen: QuerySet[StockProduction], lead: datetime.timedelta
) -> dict[tuple[int, datetime.date], int]:
    """Som per (product, afhaaldag = matrix-dag + *lead*); nullen vallen weg."""
    gesommeerd = rijen.values("product_id", "production_date").annotate(total=Sum("quantity"))
    return {
        (rij["product_id"], rij["production_date"] + lead): rij["total"]
        for rij in gesommeerd
        if rij["total"]
    }
