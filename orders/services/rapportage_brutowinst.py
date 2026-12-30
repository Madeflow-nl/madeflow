"""Brutowinst in de rapportage: omzet excl. btw min de grondstofkosten volgens het recept.

De grondstofkosten per stuk komen uit de rekenmotor (``bereken_product``), op de huidige
ingrediëntprijzen (``Ingredient.cost_per_kg``). Fail-closed: een product zonder recept, zonder
gewicht of met een ingrediënt zonder prijs heeft geen kostprijs (``None``), nooit 0 euro. Zijn
omzet telt dan niet mee in de brutowinst; ``dekking`` zegt over welk deel van de omzet de marge
gaat. Alleen lezen.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.core.exceptions import ValidationError

from core.logging import get_logger

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import Product

logger = get_logger(__name__)

TWO_PLACES = Decimal("0.01")
_NUL = Decimal("0")
# Kort: een nieuwe ingrediëntprijs staat binnen tien minuten in de rapportage.
KOSTPRIJS_CACHE_S = 600


def _sleutel(tenant_id: int, product_id: int) -> str:
    return f"rapportage-kostprijs:{tenant_id}:{product_id}"


def kostprijs_per_stuk(product: Product) -> Decimal | None:
    """Grondstofkosten van één stuk *product* volgens zijn recept, of ``None`` (fail-closed)."""
    from recipes.services.calc.bereken import Weigering, bereken_product

    try:
        uitkomst = bereken_product(product, 1, hele_batches=False)
        stuks = 1
        if isinstance(uitkomst, Weigering) and product.stuks_per_batch:
            # Zonder stuksgewicht rekent een product in hele batches (een plaat brownies).
            stuks = product.stuks_per_batch
            uitkomst = bereken_product(product, stuks, hele_batches=True)
    except (ValidationError, ValueError, ArithmeticError) as exc:
        logger.info("rapportage_kostprijs_niet_te_rekenen", product_id=product.pk, error=str(exc))
        return None
    if uitkomst is None or isinstance(uitkomst, Weigering):
        return None
    resultaat, batchplan = uitkomst
    if batchplan is not None and batchplan.planned_quantity:
        stuks = batchplan.planned_quantity
    if not resultaat.total_cost or resultaat.total_cost <= 0 or resultaat.missing_cost_ingredients:
        return None
    return resultaat.total_cost / stuks


def kostprijzen(tenant: Tenant, product_ids: Iterable[int | None]) -> dict[int, Decimal | None]:
    """Kostprijs per stuk voor elk product-id (gecachet per bakkerij en product)."""
    from products.models import Product

    ids = {pid for pid in product_ids if pid}
    sleutels = {pid: _sleutel(tenant.pk, pid) for pid in ids}
    gevonden = cache.get_many(list(sleutels.values()))
    uit: dict[int, Decimal | None] = {}
    te_rekenen = []
    for pid, sleutel in sleutels.items():
        if sleutel in gevonden:
            uit[pid] = Decimal(gevonden[sleutel]) if gevonden[sleutel] else None
        else:
            te_rekenen.append(pid)
    nieuw: dict[str, str] = {}
    if te_rekenen:
        producten = Product.objects.filter(tenant=tenant, pk__in=te_rekenen).select_related(
            "recipe", "parent__recipe"
        )
        for product in producten:
            kost = kostprijs_per_stuk(product)
            uit[product.pk] = kost
            nieuw[sleutels[product.pk]] = str(kost) if kost is not None else ""
    for pid in te_rekenen:
        if pid not in uit:
            uit[pid] = None
            nieuw[sleutels[pid]] = ""
    if nieuw:
        cache.set_many(nieuw, KOSTPRIJS_CACHE_S)
    return uit


@dataclass(frozen=True)
class Brutowinst:
    """Brutowinst over een set orderregels.

    ``winst``: omzet min grondstofkosten van de regels mét kostprijs. ``omzet_met_kostprijs``: de
    omzet waar die winst over gaat. ``omzet``: alle omzet, voor de dekking.
    """

    winst: Decimal
    kosten: Decimal
    omzet_met_kostprijs: Decimal
    omzet: Decimal

    @property
    def marge_procent(self) -> Decimal | None:
        if self.omzet_met_kostprijs <= 0:
            return None
        return (self.winst / self.omzet_met_kostprijs * 100).quantize(Decimal("0.1"))

    @property
    def dekking_procent(self) -> Decimal | None:
        if self.omzet <= 0:
            return None
        return (self.omzet_met_kostprijs / self.omzet * 100).quantize(Decimal("0.1"))

    def als_json(self) -> dict[str, Any]:
        marge = self.marge_procent
        dekking = self.dekking_procent
        heeft = self.omzet_met_kostprijs > 0 or self.kosten > 0
        return {
            "gross_profit": str(self.winst.quantize(TWO_PLACES)) if heeft else None,
            "gross_margin_pct": str(marge) if marge is not None else None,
            "cost_coverage_pct": str(dekking) if dekking is not None else None,
        }


def brutowinst(
    rijen: Iterable[Mapping[str, Any]], kost: Mapping[int, Decimal | None]
) -> Brutowinst:
    """Tel brutowinst op over rijen met ``product_id``, ``quantity`` en ``revenue_excl``."""
    winst = kosten = met = totaal = _NUL
    for rij in rijen:
        omzet = Decimal(rij["revenue_excl"] or 0)
        totaal += omzet
        per_stuk = kost.get(rij["product_id"]) if rij["product_id"] else None
        if per_stuk is None:
            continue
        regel_kost = per_stuk * Decimal(rij["quantity"] or 0)
        kosten += regel_kost
        met += omzet
        winst += omzet - regel_kost
    return Brutowinst(winst=winst, kosten=kosten, omzet_met_kostprijs=met, omzet=totaal)


def regel_winst(rij: Mapping[str, Any], kost: Mapping[int, Decimal | None]) -> dict[str, Any]:
    """Brutowinst en marge van één rij (product), of leeg zonder kostprijs."""
    b = brutowinst([rij], kost)
    if b.omzet_met_kostprijs <= 0 and b.kosten <= 0:
        return {"gross_profit": None, "gross_margin_pct": None}
    marge = b.marge_procent
    return {
        "gross_profit": str(b.winst.quantize(TWO_PLACES)),
        "gross_margin_pct": str(marge) if marge is not None else None,
    }


def brutowinst_van_qs(tenant: Tenant, qs: Any) -> Brutowinst:
    """Brutowinst over een orderregel-queryset (gegroepeerd per product)."""
    from django.db.models import Sum

    rijen = [
        {
            "product_id": r["product_id"],
            "quantity": r["quantity"],
            "revenue_excl": r["revenue_excl"],
        }
        for r in qs.values("product_id").annotate(
            quantity=Sum("quantity"), revenue_excl=Sum("total_price")
        )
    ]
    return brutowinst(rijen, kostprijzen(tenant, (r["product_id"] for r in rijen)))
