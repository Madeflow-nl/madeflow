"""Aantal pakketten opnieuw rekenen als een post-order achteraf wijzigt.

Zie docs/features/verzenden-per-post.md, "Wijzigen achteraf" (besluit 17 nov 2026, 1b).
Alleen een post-order met verzendsoort pakket die nog niets betaald heeft: dan krijgt
de verzendregel hetzelfde aantal pakketten en dezelfde gratis-drempel als bij plaatsen
(``aantal_pakketten``, ``get_effective_thresholds``). Is er al iets betaald of loopt er
een betaling of factuur, dan blijft de verzendregel staan en komt er een regel in de
logboek-tab van de order, zodat de bakker het ziet.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from orders.services.verzendquote import verzendproduct_voor_soort, verzendregel
from orders.services.verzendsoort import aantal_pakketten
from products.services.verzendproduct import TOESLAG_SOORT

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.models import Order, OrderLine
    from products.models import PriceCategory, Product

PAKKET = "pakket"


@dataclass(frozen=True)
class PakketDoel:
    """Wat de verzendregel moet zijn: product en aantal, of geen regel (gratis)."""

    product: Product | None
    aantal: int


def mag_herrekenen(order: Order) -> bool:
    """Nog niets betaald, geen open betaling en geen factuur: dan mag het bedrag mee.

    ``is_paid`` dekt contant/pin, een betaalde Mollie- of bitcoinbetaling, een kind
    van een betaalde gesplitste order en een order zonder te betalen bedrag;
    ``amount_paid`` vangt een deelbetaling (bijvoorbeeld pin bij cod). Een open
    betaling (status pending) heeft een vast bedrag, een factuur ook.
    """
    if order.invoice_id is not None or order.is_paid:
        return False
    betalingen = list(order.payments.all())
    if any(p.status == "pending" for p in betalingen):
        return False
    return order.amount_paid <= 0


def _klant(order: Order) -> tuple[PriceCategory | None, CustomerAccount | None]:
    """Prijscategorie en account zoals ``create_order`` en ``price_customer_lines``."""
    from accounts.utils import account_for_customer
    from products.models import PriceCategory

    category = getattr(order.customer, "price_category", None)
    if category is None:
        category = PriceCategory.objects.for_tenant(order.tenant).filter(is_default=True).first()
    account = account_for_customer(order.customer) if order.customer else None
    return category, account


def is_verzendregel(product: Product | None) -> bool:
    """De post-verzendregel: een verzendproduct, maar niet de toeslag kleine bestelling."""
    return bool(
        product is not None and product.is_shipping_fee and product.shipping_kind != TOESLAG_SOORT
    )


def pakket_doel(
    order: Order,
    productregels: Iterable[tuple[Product, int]],
    subtotaal_incl: Decimal,
    huidig: Product | None = None,
) -> PakketDoel | None:
    """Gewenste verzendregel van een pakket-post-order; ``None`` = niet van toepassing.

    ``productregels`` zijn de regels zonder verzendproducten; digitale producten
    tellen niet mee (gaan per mail), net als bij plaatsen. ``subtotaal_incl`` is het
    bedrag incl btw van die regels. ``huidig`` is het verzendproduct dat al op de
    order staat; dat blijft, anders hetzelfde product als bij plaatsen.
    """
    if order.shipping_method != PAKKET:
        return None
    category, account = _klant(order)
    from pricing.services import get_effective_thresholds

    drempel = get_effective_thresholds(
        tenant=order.tenant, price_category=category, account=account
    ).free_shipping_threshold
    if drempel is not None and subtotaal_incl >= drempel:
        return PakketDoel(product=None, aantal=0)
    regels = [
        verzendregel(product, aantal)
        for product, aantal in productregels
        if not product.is_shipping_fee and not product.is_digitaal
    ]
    try:
        product = huidig or verzendproduct_voor_soort(order.tenant, PAKKET)
    except ValueError:
        return None  # geen verzendproduct meer: niets herrekenen (fail-safe, geen 500)
    return PakketDoel(
        product=product, aantal=aantal_pakketten(regels, order.tenant.pakket_max_gram)
    )


def klantregels_met_pakketten(order: Order, regels: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Klantwijziging: zet het aantal pakketten in de (product-id, aantal)-lijst.

    Vóór het prijsplan, zodat de klant het nieuwe totaal ziet en de bijbetaling klopt.
    Alleen als ``mag_herrekenen``; anders ongewijzigd. Meer dan één verzendregel:
    ongewijzigd (die order heeft de bakker met de hand gemaakt).
    """
    if order.shipping_method != PAKKET or not mag_herrekenen(order) or handmatig(order):
        return regels
    from orders.services.customer_line_pricing import price_customer_lines
    from products.models import Product

    producten = (
        Product.objects.for_tenant(order.tenant)
        .select_related("parent")
        .in_bulk([pid for pid, _ in regels])
    )
    verzend = [(pid, n) for pid, n in regels if is_verzendregel(producten.get(pid))]
    overig = [(pid, n) for pid, n in regels if (pid, n) not in verzend]
    if len(verzend) > 1 or not overig or sorted(overig) == productregels_snapshot(order):
        return regels  # producten ongewijzigd: de verzendregel blijft zoals hij is
    subtotaal = _klant_subtotaal(order, price_customer_lines(order, overig)["lines"], producten)
    huidig = producten[verzend[0][0]] if verzend else None
    doel = pakket_doel(
        order, [(producten[pid], n) for pid, n in overig if pid in producten], subtotaal, huidig
    )
    if doel is None or doel.product is None:
        return overig
    return [*overig, (doel.product.pk, doel.aantal)]


def _klant_subtotaal(
    order: Order, plan: list[dict[str, Any]], producten: dict[int, Product]
) -> Decimal:
    """Drempelbedrag van een klantwijziging, zoals ``create_order`` het rekent.

    Incl btw, zonder recepten (digitaal), op het bedrag vóór actiekorting: het
    prijsplan schaalt de gekorte regel mee, dus de korting komt er naar rato bij.
    """
    korting = {
        line.product_id: (line.promo_discount or Decimal("0"), line.quantity)
        for line in order.lines.all()
    }
    subtotaal = Decimal("0")
    for rij in plan:
        product = producten.get(rij["product_id"])
        if product is None or product.is_digitaal:
            continue
        subtotaal += Decimal(rij["total_price"]) + Decimal(rij["total_tax"])
        bedrag, oud = korting.get(rij["product_id"], (Decimal("0"), 1))
        if bedrag and oud:
            subtotaal += (bedrag * rij["quantity"] / oud).quantize(Decimal("0.01"))
    return subtotaal


def handmatig(order: Order) -> bool:
    """Heeft een medewerker de verzendregel zelf gewijzigd, toegevoegd of weggehaald?

    Bron: het logboek van de order (AuditLog ``line_*`` van backoffice of kassa op een
    verzendproduct). Dan blijft de keuze van de bakker staan, ook bij latere wijzigingen.
    """
    from django.contrib.contenttypes.models import ContentType

    from core.models.audit_log import ActorType, AuditLog
    from products.models import Product

    alle = AuditLog.objects.filter(
        tenant_id=order.tenant_id,
        target_content_type=ContentType.objects.get_for_model(order.__class__),
        target_id=order.pk,
        action__in=("line_added", "line_removed", "line_quantity_changed"),
    )
    # Backoffice en kassa loggen als staff of system; alleen de klant telt niet (die
    # beheert nooit verzendregels, zijn pakket-aantal komt van deze module).
    logs = alle.exclude(actor_type=ActorType.CUSTOMER).values_list("field_changes", flat=True)
    regel_ids: set[int] = set()
    product_ids: set[int] = set()
    for fc in logs:
        fc = fc or {}
        if fc.get("product_id"):
            product_ids.add(int(fc["product_id"]))
        elif fc.get("line_id"):
            regel_ids.add(int(fc["line_id"]))
    if regel_ids:
        product_ids |= set(
            order.lines.filter(pk__in=regel_ids).values_list("product_id", flat=True)
        ) - {None}
    if not product_ids:
        return False
    return any(
        is_verzendregel(p)
        for p in Product.objects.for_tenant(order.tenant).filter(pk__in=product_ids)
    )


def _huidige_regels(order: Order) -> tuple[list[OrderLine], list[OrderLine]]:
    lines = list(order.lines.select_related("product__parent", "product__vat_category"))
    verzend = [line for line in lines if is_verzendregel(line.product)]
    return [line for line in lines if line not in verzend], verzend


def productregels_snapshot(order: Order) -> list[tuple[int | None, int]]:
    """Product en aantal van de niet-verzendregels, om te zien of er iets wijzigde."""
    overig, _verzend = _huidige_regels(order)
    return sorted(((line.product_id, line.quantity) for line in overig), key=str)


def _herrekenen_zinvol(order: Order, voor: list[tuple[int | None, int]] | None) -> bool:
    """Pakket-post-order waarvan de producten wijzigden en de bakker niet zelf koos."""
    if order.shipping_method != PAKKET:
        return False
    if voor is not None and productregels_snapshot(order) == voor:
        return False  # alleen de verzendregel of prijzen gewijzigd: keuze van de bakker
    return not handmatig(order)  # zelf gekozen verzendregel blijft staan


def _order_subtotaal(overig: list[OrderLine]) -> Decimal:
    """Drempelbedrag zoals bij plaatsen: productregels zonder recepten en vrije regels,
    incl btw, op het bedrag vóór actiekorting."""
    return sum(
        (
            (line.total_price or Decimal("0"))
            + (line.total_tax or Decimal("0"))
            + (line.promo_discount or Decimal("0"))
            for line in overig
            if line.product is not None and not line.product.is_digitaal
        ),
        Decimal("0"),
    )


def herreken_na_wijziging(
    order: Order,
    *,
    actor_user: Any = None,
    actor_type: str,
    voor: list[tuple[int | None, int]] | None = None,
) -> bool:
    """Na opslaan van een wijziging: verzendregel bijwerken of het verschil melden.

    Onbetaald: aantal pakketten, gratis (regel weg) of weer verzendkosten (regel terug,
    geprijsd zoals bij plaatsen), daarna de ordertotalen. Betaald: niets aan het
    bedrag, wel een logregel als het aantal pakketten niet meer klopt. ``True`` als
    de verzendregel veranderde. Idempotent. ``voor`` = de productregels van vóór de
    wijziging (``productregels_snapshot``); gelijk gebleven = niets doen.
    """
    if not _herrekenen_zinvol(order, voor):
        return False
    overig, verzend = _huidige_regels(order)
    if len(verzend) > 1 or not any(line.product is not None for line in overig):
        return False
    subtotaal = _order_subtotaal(overig)
    huidig = verzend[0] if verzend else None
    doel = pakket_doel(
        order,
        [(line.product, line.quantity) for line in overig if line.product is not None],
        subtotaal,
        huidig.product if huidig else None,
    )
    if doel is None:
        return False
    oud = huidig.quantity if huidig else 0
    if oud == doel.aantal:
        return False
    from orders.services.audit import log_pakketten

    if not mag_herrekenen(order):
        log_pakketten(
            order, oud, doel.aantal, herrekend=False, actor_user=actor_user, actor_type=actor_type
        )
        return False
    _zet_verzendregel(order, huidig, doel)
    order.recalculate_totals()
    log_pakketten(
        order, oud, doel.aantal, herrekend=True, actor_user=actor_user, actor_type=actor_type
    )
    return True


def _zet_verzendregel(order: Order, huidig: OrderLine | None, doel: PakketDoel) -> None:
    """Schrijf de verzendregel: weg, nieuw (prijs als bij plaatsen) of ander aantal."""
    if doel.product is None or doel.aantal < 1:
        if huidig is not None:
            huidig.delete()
        return
    if huidig is None:
        from orders.services.order_line_writer import _create_order_line

        category, account = _klant(order)
        if category is None:
            raise ValueError("Geen prijscategorie voor de verzendkosten.")
        _create_order_line(order, doel.product, doel.aantal, category, account=account)
        return
    from orders.services.customer_line_pricing import _line_totals
    from orders.services.order_vat import resolve_order_line_rate
    from orders.services.vat_mode import lines_include_vat

    display_incl = lines_include_vat(order, list(order.lines.all()))
    rate = resolve_order_line_rate(huidig)
    huidig.total_price, huidig.total_tax = _line_totals(
        huidig, huidig.unit_price, doel.aantal, rate, display_incl
    )
    huidig.quantity = doel.aantal
    huidig.save(update_fields=["quantity", "total_price", "total_tax", "updated_at"])


def fysieke_pakketten(order: Order) -> int:
    """Hoeveel pakketten er echt de deur uit gaan: het gewicht, ook als verzenden gratis is.

    Voor het label (multi collo, docs/features/verzendkoppeling.md). Alleen bij verzendsoort
    pakket; anders 1. Zelfde rekenregel als de verzendkosten (``aantal_pakketten``).
    """
    if order.shipping_method != PAKKET:
        return 1
    overig, _verzend = _huidige_regels(order)
    regels = [
        verzendregel(line.product, line.quantity)
        for line in overig
        if line.product is not None and not line.product.is_digitaal
    ]
    return aantal_pakketten(regels, order.tenant.pakket_max_gram)
