"""Bedenktijd van een post-bestelling: tot wanneer herroepen kan en wat nog herroepbaar is.

Zie ``docs/features/herroeping.md`` (Termijn). Eén bron voor de webshop-knop, de API
en de services. Bij twijfel blijft de knop open: nooit te vroeg dicht, ook niet als de
bakker te vroeg op bezorgd klikt (besluit checkplan herroepingsknop).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from django.core.cache import cache
from django.db.models import Max, Sum
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from core.constants import (
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_SHIPPING,
)
from orders.models import HerroepingRegel, Order, RetourRegel, RetourStatus

if TYPE_CHECKING:
    from core.models import Tenant

BEDENKTIJD_DAGEN = 14
# Een pakket is uiterlijk twee dagen na de verzenddag bezorgd; zonder bezorgmoment telt dat.
POST_MARGE_DAGEN = 2
HERROEPBARE_STATUSSEN = (
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_COMPLETED,
)
VERZONDEN_STATUSSEN = (ORDER_STATUS_READY_SHIPPING, ORDER_STATUS_COMPLETED)

# NL-bron; ``herroepbare_regels`` vertaalt bij het opbouwen naar de taal van de klant (75T009).
REDEN_GEEN_BEDENKTIJD = gettext_noop("Dit product valt niet onder de bedenktijd.")
REDEN_AL_HERROEPEN = gettext_noop("Dit product is al herroepen of teruggestuurd.")


def is_post_bestelling(order: Order) -> bool:
    """Alleen bezorging per post valt onder de herroepknop (besluit 3a)."""
    return order.fulfilment_type == "delivery" and bool(order.shipping_method)


def bedenktijd_tot(order: Order, *, met_verzendmoment: bool = True) -> datetime | None:
    """Laatste moment (einde dag, Europe/Amsterdam) waarop herroepen kan.

    Pas als de bestelling bezorgd is (``completed``): de laatste van (``completed_at``,
    ``delivery_date`` + 2 dagen, de dag waarop hij echt op onderweg ging + 2 dagen) plus
    14 dagen. ``None`` = open zonder einde: nog niet
    verzonden, nog onderweg (de geplande ``delivery_date`` zegt niets als er later
    verstuurd is; koude blik 8 okt), of geen van beide datums bekend.
    """
    if order.status != ORDER_STATUS_COMPLETED:
        return None
    kandidaten: list[date] = []
    if order.completed_at is not None:
        kandidaten.append(timezone.localtime(order.completed_at).date())
    verzonden_op = _verzonden_op(order) if met_verzendmoment else None
    if verzonden_op is not None:
        # Het echte vertrek, niet de geplande dag: ook als de bakker te vroeg op bezorgd klikt.
        kandidaten.append(verzonden_op + timedelta(days=POST_MARGE_DAGEN))
    if order.delivery_date is not None:
        kandidaten.append(order.delivery_date + timedelta(days=POST_MARGE_DAGEN))
    if not kandidaten:
        return None
    laatste_dag = max(kandidaten) + timedelta(days=BEDENKTIJD_DAGEN)
    return timezone.make_aware(datetime.combine(laatste_dag, time.max))


def _verzonden_op(order: Order) -> date | None:
    """Dag waarop de bestelling op onderweg ging (laatste overgang), of ``None``."""
    from orders.models import OrderStatusLog

    moment = (
        OrderStatusLog.objects.filter(order=order, new_status=ORDER_STATUS_READY_SHIPPING)
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    return timezone.localtime(moment).date() if moment is not None else None


def bedenktijd_open(order: Order, nu: datetime | None = None) -> bool:
    """Kan de klant deze bestelling nu nog herroepen? Ontbrekende datums = open."""
    if not is_post_bestelling(order) or order.status not in HERROEPBARE_STATUSSEN:
        return False
    nu = nu or timezone.now()
    if order.completed_at is not None:
        # Het verzendmoment ligt vóór bezorgd en verlengt dus hooguit 2 dagen: alleen in dat
        # venster de statuslog lezen (scheelt een query per bestelling in Mijn bestellingen).
        zonder = bedenktijd_tot(order, met_verzendmoment=False)
        if zonder is not None and nu <= zonder:
            return True
        if zonder is not None and nu > zonder + timedelta(days=POST_MARGE_DAGEN):
            return False
    tot = bedenktijd_tot(order)
    return tot is None or nu <= tot


def open_herroepen(order: Order, regels: list[Any]) -> dict[int, int]:
    """Per orderregel-id: hoeveel herroepen stuks er nog in de bestelling zitten.

    Herroepen min wat de bakker sindsdien uit de orderregel haalde (besteld bij het herroepen
    min het huidige aantal; besluit 8 okt: vóór verzending pas je de bestelling aan).
    Zo telt het goed of de bakker de regel nu verlaagde of niet. Herroepingen waarvan de retour
    geannuleerd is tellen niet: de klant kan dan opnieuw aanmelden (het record blijft staan).
    """
    rijen = (
        HerroepingRegel.objects.filter(
            herroeping__order=order, herroeping__tenant=order.tenant_id, orderregel__isnull=False
        )
        .exclude(herroeping__retour__status=RetourStatus.GEANNULEERD)
        .values("orderregel_id")
        .annotate(n=Sum("aantal"), besteld=Max("besteld_aantal"))
    )
    aantallen = {r.pk: r.quantity for r in regels}
    uitkomst: dict[int, int] = {}
    for rij in rijen:
        nu = aantallen.get(rij["orderregel_id"])
        if nu is None:
            continue
        eruit = max((rij["besteld"] or nu) - nu, 0)
        uitkomst[rij["orderregel_id"]] = max(rij["n"] - eruit, 0)
    return uitkomst


def _al_gebruikt(order: Order, regels: list[Any]) -> dict[int, int]:
    """Per orderregel-id: open herroepen plus retouren die niet aan een herroeping hangen.

    Een retour binnen de bedenktijd hangt aan een herroeping (besluit 6b) en telt dan via
    de herroeping, niet dubbel. Geannuleerde losse retouren tellen niet.
    """
    gebruikt = open_herroepen(order, regels)
    los_retour = (
        RetourRegel.objects.filter(
            retour__order=order, retour__tenant=order.tenant_id, retour__herroepingen__isnull=True
        )
        .exclude(retour__status=RetourStatus.GEANNULEERD)
        .values_list("orderregel_id")
        .annotate(n=Sum("aantal"))
    )
    for regel_id, n in los_retour:
        gebruikt[regel_id] = gebruikt.get(regel_id, 0) + n
    return gebruikt


def herroepbare_regels(tenant: Tenant, order: Order) -> list[dict[str, Any]]:
    """Regels die de klant kan kiezen, met het maximum en waarom niet als het niet kan.

    Fail-closed op tenant: een order van een andere bakker geeft een lege lijst.
    Verzendproducten en regels zonder product vallen weg; regels zonder ruimte blijven
    zichtbaar maar niet kiesbaar. De reden staat in de actieve taal (de klant, via de API).
    """
    # audit: geen gebruikersactie - readonly berekening
    if order.tenant_id != tenant.pk or not is_post_bestelling(order):
        return []
    orderregels = list(order.lines.select_related("product").order_by("pk"))
    gebruikt = _al_gebruikt(order, orderregels)
    regels: list[dict[str, Any]] = []
    for regel in orderregels:
        product = regel.product
        if product is None or product.is_shipping_fee:
            continue
        ruimte = max(regel.quantity - gebruikt.get(regel.pk, 0), 0)
        reden = ""
        if not product.retourneerbaar:
            reden = gettext(REDEN_GEEN_BEDENKTIJD)
        elif ruimte == 0:
            reden = gettext(REDEN_AL_HERROEPEN)
        regels.append(
            {
                "orderregel_id": regel.pk,
                "naam": (
                    f"{product.name} ({product.variant_name})"
                    if product.variant_name
                    else product.name
                ),
                "max": ruimte if not reden else 0,
                "kiesbaar": not reden,
                "reden_niet_kiesbaar": reden,
            }
        )
    return regels


HERROEPEN_PAD = "/herroepen/"
_TOON_CACHE_SLEUTEL = "herroepen-toon:{tenant_id}"


def herroepen_stand(order: Order) -> dict[str, Any] | None:
    """Ingang "Herroepen" bij een bestelling: de link en of de bedenktijd nog loopt.

    ``None`` als de knop er niet hoort (geen post, onbetaald, geannuleerd). Geen query.
    """
    # audit: geen gebruikersactie - readonly weergave voor de klant
    if not is_post_bestelling(order) or order.status not in HERROEPBARE_STATUSSEN:
        return None
    query = urlencode({"bestelling": order.order_number or ""})
    return {"open": bedenktijd_open(order), "url": f"{HERROEPEN_PAD}?{query}"}


def toon_herroepen(tenant: Tenant) -> bool:
    """Hoort de link "Bestelling herroepen" in de footer? Ja zodra er ooit per post besteld is.

    Zelfde regel als de schakelaar "Alleen per post" in de orderlijst. Gecachet per
    tenant: ja een dag (wordt nooit meer nee), nee vijf minuten.
    """
    # audit: geen gebruikersactie - readonly weergave
    sleutel = _TOON_CACHE_SLEUTEL.format(tenant_id=tenant.pk)
    bekend = cache.get(sleutel)
    if bekend is not None:
        return bool(bekend)
    toon = bool(Order.objects.for_tenant(tenant).exclude(shipping_method="").exists())
    cache.set(sleutel, toon, 86400 if toon else 300)
    return toon


def dekt_hele_bestelling(order: Order) -> bool:
    """Dekken de herroepingen samen elk product van de bestelling volledig?

    Verzendproducten en vrije regels (zonder product, niet herroepbaar) tellen niet mee. Een
    product zonder bedenktijd (levende desem) maakt het nooit "hele bestelling": dat moet nog
    steeds verstuurd worden.
    """
    # audit: geen gebruikersactie - readonly berekening
    regels = [
        r
        for r in order.lines.select_related("product")
        if r.product is not None and not r.product.is_shipping_fee
    ]
    herroepen = open_herroepen(order, regels)
    return bool(regels) and all(herroepen.get(r.pk, 0) >= r.quantity for r in regels)
