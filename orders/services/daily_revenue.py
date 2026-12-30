"""Dagomzet-generatie service.

Genereert DailyRevenue records vanuit bestellingen die niet via
de factuurstroom gaan (iDEAL, contant/pin, toonbank).
Per dag per locatie.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Q, QuerySet

from core.constants import (
    COUNTER_PAYMENT_METHODS,
    GIFT_VOUCHER_METHOD,
    TERMINAL_PAYMENT_METHODS,
)
from orders.models import DailyRevenue, Order, OrderLine
from orders.services.accounting_lines import (
    SHIPPING_LEDGER_CATEGORY,
    LedgerGroup,
    build_accounting_lines,
    ledger_category_for_line,
)
from orders.services.enkelvoudige_bon_boeking import (
    alleen_met_bon_betaald,
    met_bontarief,
    trek_bondelen_af,
)
from orders.services.order_vat import resolve_order_line_rate
from orders.services.revenue_selection import completion_day_q, online_q, with_paid_flag
from orders.services.vat_mode import lines_include_vat
from payments.models import Payment
from payments.services_btcpay import BITCOIN_METHOD
from payments.services_terminal import POS_METHOD
from payments.terminal_providers import provider_for_payment
from pricing.vat import compute_vat_breakdown

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Any

    from core.models import Tenant
    from orders.models import PickupLocation

logger = logging.getLogger(__name__)

# Oude private naam blijft bestaan (tests en lezers importeren hem); de bron is
# accounting_lines.ledger_category_for_line, gedeeld met de factuur-snapshot.
_get_ledger_category = ledger_category_for_line

# Pin via de eigen terminal (CCV of Pin Vandaag): eigen boekgroep, niet via Mollie.
TERMINAL_GROUP = TERMINAL_PAYMENT_METHODS[0]


def _boekmethode(payment_method: str, terminal_method: str = "") -> str:
    """Vertaal een ``Payment.method`` naar de groep waarop de dagomzet boekt.

    ``Payment.method`` is een providerveld ("ideal", "bancontact", "creditcard",
    en bij Mollie vaak nog leeg tot de webhook binnen is). Voor de boeking telt
    alleen waar het geld terechtkomt: de balie (kas), de eigen bitcoin-wallet, of
    een provider die later uitbetaalt. Alles wat niet aan de balie of in bitcoin
    is voldaan, komt via Mollie binnen en hoort dus op de tussenrekening.

    De pinterminal (``POS_METHOD``) volgt zijn aanbieder (``terminal_method``, de
    betaalwijze van de stekker, ADR-0020): de Mollie-terminal is "mollie" (dat geld
    komt met de Mollie-uitbetaling binnen, nooit in de la), de eigen terminal via
    CCV of Pin Vandaag is "ccv" (die aanbieder betaalt zelf uit). De Mollie-terminal
    viel hier eerder onder "pin" en landde daardoor sinds v2.83.0 op het kasboek (bij
    een bakkerij EUR 1.699,68 van 10 t/m 27 sep 2026, terwijl de kastelling zonder
    die pin op nul sloot). "pin" blijft alleen voor handmatig geboekte pin zonder
    terminal.
    """
    if payment_method == POS_METHOD:
        return TERMINAL_GROUP if terminal_method == TERMINAL_GROUP else "mollie"
    if payment_method in (*COUNTER_PAYMENT_METHODS, GIFT_VOUCHER_METHOD):
        return payment_method
    if payment_method == BITCOIN_METHOD:
        return "bitcoin"
    return "mollie"


_ZERO = Decimal("0.00")


def _aggregate_revenue(
    orders: list[Order],
    lines: Iterable[OrderLine],
    *,
    incl_grondslag_betaald: bool = True,
    zonder_bonaftrek: bool = False,
) -> tuple[
    Decimal,
    Decimal,
    Decimal,
    dict[str, dict[str, Any]],
    dict[str, Decimal],
    dict[str, Decimal],
    dict[str, Decimal],
]:
    """Aggregeer dagomzet uit orders + regels.

    Grondslag (excl) en category-breakdown worden per regel opgeteld (behalve de
    afrondingscent in de incl-stand, zie hieronder). De BTW
    komt PER TARIEF: per order, in de stand van die order (``lines_include_vat``),
    via ``pricing.vat`` - zelfde methode als de factuur, zodat de dagomzet-btw
    sluit met de factuurstroom van dezelfde orders. Retourneert positieve
    waarden; de correctie-boeking negeert ze.

    In de incl-stand is het betaalde bedrag de waarheid: per order per tarief is de
    grondslag ``incl - btw``, niet de som van de per regel afgeronde regel-excl. Het
    verschil (afrondingscenten) landt op de categorie met de grootste regel van dat
    tarief, met de categorie-btw er even ver tegenin, zodat ``excl + tax`` per
    categorie gelijk blijft aan het regel-incl. Zo sluit de boeking op het geld en
    op de factuur van dezelfde order (PLAN_DAGOMZET_CENT). In de excl-stand is het
    verschil altijd 0. Een categorie-excl is daardoor niet altijd de som van haar
    regels; die som staat apart in :func:`lines_excl_total`.
    ``incl_grondslag_betaald=False`` rekent op de oude manier (grondslag = regelsom),
    voor een terugboeking van een dagomzet van vóór deze rekenwijze.
    ``zonder_bonaftrek=True`` slaat de aftrek van enkelvoudige bonnen over: voor een
    correctie op alleen de veranderde regels van een order waarvan de bon al in de
    geboekte dagomzet is afgetrokken (inwisselen na het boeken weigert).

    ``payment_split`` rekent het regel-gebaseerde incl (``order_excl + order_vat``)
    per order toe aan zijn betaalgroepen (per betaling verdeeld), uit DEZELFDE bron als ``total_incl``.
    Daardoor geldt ``sum(payment_split.values()) == total_incl`` exact (balans),
    ook als ``order.total`` per cent afwijkt.

    Returns ``(total_excl, total_vat, total_incl, category_agg, base_by_rate,
    amount_by_rate, payment_split)``.
    """
    category_agg: dict[str, dict[str, Any]] = {}
    base_by_rate: dict[str, Decimal] = defaultdict(Decimal)
    lines_by_order: dict[int, list[OrderLine]] = defaultdict(list)
    ledger_cat_by_line: dict[int, str] = {}
    total_excl = _ZERO

    for line in lines:
        line_excl = line.total_price or _ZERO
        total_excl += line_excl
        rate_key = str(resolve_order_line_rate(line))
        base_by_rate[rate_key] += line_excl
        lines_by_order[line.order_id].append(line)

        ledger_cat = _get_ledger_category(line)
        ledger_cat_by_line[id(line)] = ledger_cat
        cat = category_agg.setdefault(
            ledger_cat,
            {
                "ledger_category": ledger_cat,
                "category_name": _get_category_name(line, ledger_cat),
                "excl_vat": _ZERO,
                "tax": _ZERO,
                "base_by_rate": defaultdict(Decimal),
            },
        )
        cat["excl_vat"] += line_excl
        cat["base_by_rate"][rate_key] += line_excl
        # Per regel; in de incl-stand verschuift _boek_afrondingscent hier de afrondingscent.
        cat["tax"] += line.total_tax or _ZERO

    # BTW per tarief, per order in de juiste stand, over de dag opgeteld. Tegelijk
    # het regel-incl per order toerekenen aan zijn betaalmethode (balans-veilig).
    amount_by_rate: dict[str, Decimal] = defaultdict(Decimal)
    payment_split: dict[str, Decimal] = defaultdict(Decimal)
    # Een betaalde Payment weet hoe er WERKELIJK betaald is; ``order.payment_method``
    # weet alleen wat er bij het bestellen gekozen werd en wordt daarna niet meer
    # bijgewerkt. Een "cod"-order (afrekenen bij afhalen) die de klant alsnog via
    # een betaallink voldoet blijft dus "cod" heten terwijl het geld bij Mollie
    # binnenkomt - en landde daardoor op het kasboek. POS_METHOD was hier al de
    # uitzondering op die regel; sinds de kassa ook contant en bitcoin vastlegt
    # geldt hetzelfde voor elke provider, dus is de Payment nu over de hele linie
    # leidend. Zonder betaalde Payment (op rekening, nog niet betaald) valt hij
    # terug op het order-veld. Gemengd betaald: elke betaalgroep zijn deel.
    betalingen_per_order, bonnen_per_order = _betalingen_en_enkelvoudige_bonnen(
        orders, bonaftrek=not zonder_bonaftrek
    )
    for order in orders:
        order_lines = lines_by_order.get(order.pk, [])
        if not order_lines:
            continue
        incl = lines_include_vat(order, order_lines)
        vat_lines = [
            (
                (line.total_price or _ZERO) + ((line.total_tax or _ZERO) if incl else _ZERO),
                resolve_order_line_rate(line),
            )
            for line in order_lines
        ]
        order_excl = sum((line.total_price or _ZERO for line in order_lines), _ZERO)
        order_vat = _ZERO
        for rate, bucket in compute_vat_breakdown(vat_lines, prices_include_vat=incl).items():
            rate_key = str(rate)
            amount_by_rate[rate_key] += bucket.vat
            order_vat += bucket.vat
            if incl and incl_grondslag_betaald:
                delta = _boek_afrondingscent(
                    [ln for ln in order_lines if resolve_order_line_rate(ln) == rate],
                    bucket.base_excl,
                    rate_key,
                    category_agg,
                    ledger_cat_by_line,
                )
                base_by_rate[rate_key] += delta
                total_excl += delta
                order_excl += delta
        # Enkelvoudige cadeaubon: al omzet bij de verkoop, dus hier van de omzet af en geen
        # ontvangst (orders/services/enkelvoudige_bon_boeking.py).
        base_off, vat_off = trek_bondelen_af(
            order_lines,
            bonnen_per_order.get(order.pk, []),
            category_agg,
            ledger_cat_by_line,
            (base_by_rate, amount_by_rate),
        )
        total_excl -= base_off
        order_excl -= base_off
        order_vat -= vat_off
        # Payment-leidend, per betaling verdeeld (zie _verdeel_over_betalingen).
        betalingen = betalingen_per_order.get(order.pk)
        if not betalingen:
            if not alleen_met_bon_betaald(order.pk, bonnen_per_order, order_excl + order_vat):
                payment_split[order.payment_method] += order_excl + order_vat
            continue
        for groep, bedrag in _verdeel_over_betalingen(order_excl + order_vat, betalingen).items():
            payment_split[groep] += bedrag

    total_vat = sum(amount_by_rate.values(), _ZERO)
    total_incl = total_excl + total_vat
    return (
        total_excl,
        total_vat,
        total_incl,
        category_agg,
        base_by_rate,
        amount_by_rate,
        payment_split,
    )


KASGELD_GROEP = "contant"
LA_SCHEIDING = "@"


def _contant_per_la(payment: Payment) -> str:
    """Contant uit een andere la dan de standaardla krijgt de la erbij (PLAN_KASLADES COMMIT_4).

    ``contant@<la>`` blijft intern; in ``payment_breakdown`` wordt het ``{"method": "contant",
    "kaslade": <la>}``. Een bakkerij met één la houdt gewoon ``contant``, dus niets verandert.
    """
    from kassa.services.kaslade_betaling import la_van_betaling

    la = la_van_betaling(payment)
    return KASGELD_GROEP if la.standaard else f"{KASGELD_GROEP}{LA_SCHEIDING}{la.pk}"


def boekgroep_van(payment: Payment) -> str:
    """De boekgroep van één betaling; contant uit een andere la als ``contant@<la>``."""
    terminal_method = ""
    if payment.method == POS_METHOD:
        # Fail-closed: een onbekende aanbieder stopt de dag in plaats van stil "mollie".
        provider = provider_for_payment(payment)
        terminal_method = provider.order_payment_method if provider else ""
    groep = _boekmethode(str(payment.method or ""), terminal_method)
    return _contant_per_la(payment) if groep == KASGELD_GROEP else groep


def _betalingen_per_order(orders: list[Order]) -> dict[int, list[tuple[str, Decimal]]]:
    """Per order de betaalde Payments als ``(boekgroep, bedrag)``, oudste eerst."""
    betalingen: dict[int, list[tuple[str, Decimal]]] = defaultdict(list)
    for payment in Payment.objects.filter(
        order_id__in=[order.pk for order in orders],
        status="paid",
    ).order_by("created_at", "pk"):
        order_id = payment.order_id
        if order_id is None:
            continue
        betalingen[order_id].append((boekgroep_van(payment), payment.amount or _ZERO))
    return betalingen


def _betalingen_en_enkelvoudige_bonnen(
    orders: list[Order], *, bonaftrek: bool = True
) -> tuple[dict[int, list[tuple[str, Decimal]]], dict[int, list[tuple[Decimal, Decimal]]]]:
    """Als ``_betalingen_per_order``, maar een enkelvoudige bonbetaling apart als (tarief, bedrag).

    Eén query: het tarief van de bon komt als subquery mee (``met_bontarief``).
    ``bonaftrek=False``: de bonbetaling telt nergens mee (geen aftrek, geen ontvangst).
    """
    betalingen: dict[int, list[tuple[str, Decimal]]] = defaultdict(list)
    bonnen: dict[int, list[tuple[Decimal, Decimal]]] = defaultdict(list)
    for payment in met_bontarief(
        Payment.objects.filter(order_id__in=[order.pk for order in orders], status="paid")
    ).order_by("created_at", "pk"):
        order_id = payment.order_id
        if order_id is None:
            continue
        tarief = getattr(payment, "bon_tarief", None)
        if tarief is not None and payment.method == GIFT_VOUCHER_METHOD:
            if bonaftrek:
                bonnen[order_id].append((Decimal(tarief), payment.amount or _ZERO))
            continue
        betalingen[order_id].append((boekgroep_van(payment), payment.amount or _ZERO))
    return betalingen, bonnen


def _verdeel_over_betalingen(
    totaal: Decimal, betalingen: list[tuple[str, Decimal]]
) -> dict[str, Decimal]:
    """Verdeel het regeltotaal van een order over zijn betaalgroepen (COMMIT_22a).

    Eén betaalgroep krijgt alles, zoals voorheen. Bij gemengd betalen krijgt de
    laatste betaling eerst haar bedrag (bij een toevoeging is dat de bijbetaling),
    dan de voorlaatste, enzovoort; de oudste betaling vangt de rest op. Zo sluit de
    verdeling altijd exact op ``totaal`` en wordt geen groep negatief. Een totaal van
    nul of lager (correctieregels) gaat geheel naar de laatste groep.
    """
    groepen = {groep for groep, _ in betalingen}
    if len(groepen) == 1:
        return {betalingen[0][0]: totaal}
    if totaal <= _ZERO:
        return {betalingen[-1][0]: totaal}
    verdeling: dict[str, Decimal] = defaultdict(Decimal)
    rest = totaal
    for groep, bedrag in reversed(betalingen[1:]):
        deel = min(max(bedrag, _ZERO), rest)
        verdeling[groep] += deel
        rest -= deel
    verdeling[betalingen[0][0]] += rest
    return {groep: bedrag for groep, bedrag in verdeling.items() if bedrag != _ZERO}


def _boek_afrondingscent(
    rate_lines: list[OrderLine],
    base_excl: Decimal,
    rate_key: str,
    category_agg: dict[str, dict[str, Any]],
    ledger_cat_by_line: dict[int, str],
) -> Decimal:
    """Zet het verschil tussen de incl-grondslag en de regelsom op een categorie.

    Incl-stand, een order, een tarief: ``base_excl`` (incl min btw) min de som van
    de regel-excl. Dat verschil landt op de categorie met de grootste regel; haar
    ``tax`` gaat even ver omlaag zodat ``excl_vat + tax`` het regel-incl blijft.
    Retourneert het verschil, zodat de caller de tarief- en ordertotalen bijwerkt.
    """
    delta = base_excl - lines_excl_total(rate_lines)
    if delta == _ZERO:
        return _ZERO
    largest = max(rate_lines, key=lambda ln: abs(ln.total_price or _ZERO))
    cat = category_agg[ledger_cat_by_line[id(largest)]]
    cat["excl_vat"] += delta
    cat["base_by_rate"][rate_key] += delta
    cat["tax"] -= delta
    return delta


def lines_excl_total(lines: Iterable[OrderLine]) -> Decimal:
    """Som van de regelbedragen excl btw (``OrderLine.total_price``).

    Anders dan ``total_excl_vat`` telt deze som altijd op over dagomzet en
    correcties (geen afronding per order), dus hierop leunen de upsell-guard en
    de integriteitscheck. Opgeslagen als ``DailyRevenue.lines_excl_vat``.
    """
    return sum((line.total_price or _ZERO for line in lines), _ZERO)


def _betaalregel(method: str, amount: Decimal) -> dict[str, str]:
    """Eén regel van ``payment_breakdown``; contant uit een andere la draagt de la mee."""
    if LA_SCHEIDING in method:
        groep, la = method.split(LA_SCHEIDING, 1)
        return {"method": groep, "amount": str(amount), "kaslade": la}
    return {"method": method, "amount": str(amount)}


def payment_breakdown_rows(per_groep: dict[str, Decimal]) -> list[dict[str, str]]:
    """``payment_breakdown`` voor bedragen per boekgroep."""
    return [_betaalregel(groep, bedrag) for groep, bedrag in per_groep.items()]


def verdeling_gemengd(orders: list[Order]) -> dict[int, dict[str, Decimal]]:
    """Per order die in delen betaald is het totaal per boekgroep (zonder la); de rest ontbreekt.

    Voor schermen: één query als er niets gemengd is, anders die plus de betalingen.
    """
    gemengd = set(
        Payment.objects.filter(order_id__in=[o.pk for o in orders], status="paid")
        .values("order_id")
        .annotate(aantal=Count("pk"))
        .filter(aantal__gt=1)
        .values_list("order_id", flat=True)
    )
    uit: dict[int, dict[str, Decimal]] = {}
    for order in orders:
        if order.pk not in gemengd:
            continue
        betalingen = _betalingen_per_order([order])[order.pk]
        per: dict[str, Decimal] = defaultdict(Decimal)
        for groep, bedrag in _verdeel_over_betalingen(order.total or _ZERO, betalingen).items():
            per[groep.split(LA_SCHEIDING, 1)[0]] += bedrag
        uit[order.pk] = dict(per)
    return uit


def _format_breakdowns(
    category_agg: dict[str, dict[str, Any]],
    base_by_rate: dict[str, Decimal],
    amount_by_rate: dict[str, Decimal],
    payment_split: dict[str, Decimal],
    sign: Decimal = Decimal("1"),
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    """Bouw de category-, vat- en payment-breakdown snapshot-lijsten (met sign)."""
    category_breakdown = [
        {
            "ledger_category": str(v["ledger_category"]),
            "category_name": str(v["category_name"]),
            "excl_vat": str(sign * v["excl_vat"]),
            "tax": str(sign * v["tax"]),
        }
        for v in category_agg.values()
    ]
    vat_breakdown = [
        {
            "rate": rate_key,
            "base": str(sign * base_by_rate[rate_key]),
            "amount": str(sign * amount_by_rate.get(rate_key, _ZERO)),
        }
        for rate_key in base_by_rate
    ]
    payment_breakdown = [
        _betaalregel(method, sign * amount) for method, amount in payment_split.items()
    ]
    return category_breakdown, vat_breakdown, payment_breakdown


def format_ledger_vat_breakdown(
    category_agg: dict[str, dict[str, Any]],
    base_by_rate: dict[str, Decimal],
    amount_by_rate: dict[str, Decimal],
    sign: Decimal = Decimal("1"),
) -> list[dict[str, str]]:
    """Bouw de ``ledger_vat_breakdown``-snapshot: per grootboek x tarief, sluitend per tarief.

    De grondslag per (grootboek, tarief) komt uit ``category_agg``; de canonieke
    grondslag en btw per tarief uit ``base_by_rate``/``amount_by_rate``. De btw wordt
    via ``accounting_lines.build_accounting_lines`` verdeeld (rest op de laatste regel),
    dus per tarief is ``som(amount) == vat_breakdown.amount`` exact.
    """
    groups = [
        LedgerGroup(ledger_category=ledger_cat, rate=Decimal(rate_key), base=base)
        for ledger_cat, cat in category_agg.items()
        for rate_key, base in cat["base_by_rate"].items()
    ]
    canonical = {
        Decimal(rate_key): (base, amount_by_rate.get(rate_key, _ZERO))
        for rate_key, base in base_by_rate.items()
    }
    return [
        {
            "ledger_category": line.ledger_category,
            "rate": str(line.rate),
            "base": str(sign * line.base),
            "amount": str(sign * line.vat),
        }
        for line in build_accounting_lines(groups, canonical)
    ]


def orders_for_day(tenant: Tenant, target_date: date) -> QuerySet[Order]:
    """De bestellingen die op deze dag in de dagomzet horen en er nog niet in staan.

    Eén bron voor ``generate_daily_revenue`` en de proefstand van de inhaalrun
    (``accounting_catchup``), zodat die lijst precies toont wat er geboekt wordt.
    """
    orders: QuerySet[Order] = (
        with_paid_flag(
            Order.objects.filter(
                Q(invoice__isnull=True) | Q(invoice__via_dagomzet=True),
                tenant=tenant,
                daily_revenue__isnull=True,
            )
        )
        # mollie/bitcoin = besteldag; balie en achteraf betaald = voltooid-dag
        # (geld-binnen-dag). Zie orders/services/revenue_selection.py.
        .filter(
            online_q(order_date__date=target_date)
            | completion_day_q(completed_at__date=target_date)
        )
        # Revenue exactly-once bij splits (COMMIT_4): de BETAALDE split-parent
        # blijft de omzet-drager — hij matcht alleen het mollie-pad (een
        # split-parent is nooit 'completed', dus cod/contant/pin raken hem niet)
        # en telt via het daily_revenue__isnull-filter precies 1x, timing-
        # onafhankelijk (split vóór of ná de nachtrun). De kinderen die de
        # betaalstatus van de moeder erven (paid_via_split_parent) worden hier
        # uitgesloten, zodat de €X nooit dubbel telt.
        # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md (Revenue-carve-out).
        .exclude(paid_via_split_parent=True)
        # Interne bestellingen voor eigen verkooppunten zijn nooit omzet, ook niet
        # als een cod-bestelling van nul euro: anders landt er een DailyRevenue
        # (en een boeking) voor. Zie docs/features/eigen-verkooppunten.md.
        .exclude(created_via="intern").select_related("pickup_location")
    )
    return orders


def generate_daily_revenue(tenant: Tenant, target_date: date) -> list[DailyRevenue]:
    """Genereer dagomzet-boekingen voor een datum. Een per locatie.

    Geld-binnen-dag: elk betaalpad filtert op zijn eigen datumveld (de dag dat
    het geld binnenkomt). On_account valt eruit (loopt via factuur).
    - mollie/bitcoin -> status in REVENUE_STATUSES op order_date__date
      (besteldag: de klant betaalt online bij het plaatsen; een bitcoin-order
      wordt pas 'processing' na InvoiceSettled, net als mollie na de webhook).
    - cod/contant/pin -> status 'completed' op completed_at__date (voltooid-dag).

    Orders met completed_at IS NULL (geparkeerde historie van voor de cutover)
    matchen nooit een voltooid-dag en blijven dus buiten de selectie.

    Eén run per bakkerij tegelijk: de nachtrun, de knop en een late bestelling kunnen
    dezelfde dag tegelijk opbouwen, en voor een dag zonder locatie vangt de unieke
    constraint een dubbele rij niet af. De tweede wacht en vindt dan de rij van de eerste.
    """
    with transaction.atomic():
        lock_revenue_run(tenant)
        return _generate_for_day(tenant, target_date)


# Vaste eerste sleutel voor pg_advisory_xact_lock(int, int); los van de andere naamruimtes.
_REVENUE_LOCK_NAMESPACE = 1146242390


def lock_revenue_run(tenant: Tenant) -> None:
    """Slot per bakkerij tot het einde van de transactie; geen slot op de bakkerij-rij zelf."""
    if connection.vendor != "postgresql":
        return  # SQLite (lokale tests) kent dit slot niet en schrijft toch al één voor één
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [_REVENUE_LOCK_NAMESPACE, tenant.pk])


def _generate_for_day(tenant: Tenant, target_date: date) -> list[DailyRevenue]:
    orders = orders_for_day(tenant, target_date)

    if not orders.exists():
        return []

    # Groepeer per locatie
    location_groups: dict[int | None, list[Order]] = defaultdict(list)
    for order in orders:
        loc_id = order.pickup_location_id
        location_groups[loc_id].append(order)

    results: list[DailyRevenue] = []
    for loc_id, loc_orders in location_groups.items():
        dr = _build_daily_revenue(tenant, target_date, loc_id, loc_orders)
        if dr:
            results.append(dr)

    return results


def generate_daily_revenue_range(
    tenant: Tenant, date_from: date, date_to: date
) -> list[DailyRevenue]:
    """Inhaalrun: genereer dagomzet voor alle dagen in range (inclusief)."""
    results: list[DailyRevenue] = []
    current = date_from
    while current <= date_to:
        results.extend(generate_daily_revenue(tenant, current))
        current += timedelta(days=1)
    return results


# Zo ver kijkt de nachtrun terug naar nakomers (gelijk aan het offline-venster van de kassa).
NAKOMERS_DAGEN = 7


def genereer_nakomers(tenant: Tenant, tot_en_met: date) -> list[DailyRevenue]:
    """Boek balie-orders die pas na de nachtrun binnenkwamen op hun eigen dag.

    Een offline kassaverkoop krijgt als ``completed_at`` het moment van afrekenen
    (``kassa.services.offline_kassa.zet_offline_tijdstip``). Komt hij pas door
    nadat die dag gegenereerd is, dan pakt de inhaalrun hem niet meer op (die
    begint na de laatste dagomzet). Deze stap zoekt de dagen van de laatste
    ``NAKOMERS_DAGEN`` met een voltooide contant/pin/cod-order zonder dagomzet en
    genereert die dag opnieuw; ``_build_daily_revenue`` voegt dan samen
    (nog niet gepusht) of maakt een plus-correctie (al in de boekhouding).
    """
    vanaf = tot_en_met - timedelta(days=NAKOMERS_DAGEN)
    dagen = (
        with_paid_flag(
            Order.objects.filter(
                Q(invoice__isnull=True) | Q(invoice__via_dagomzet=True),
                tenant=tenant,
                daily_revenue__isnull=True,
            )
        )
        .filter(completion_day_q(completed_at__date__gte=vanaf, completed_at__date__lte=tot_en_met))
        .exclude(paid_via_split_parent=True)
        .exclude(created_via="intern")
        .dates("completed_at", "day")
    )
    results: list[DailyRevenue] = []
    for dag in dagen:
        results.extend(generate_daily_revenue(tenant, dag))
    return results


def _build_daily_revenue(
    tenant: Tenant,
    target_date: date,
    location_id: int | None,
    orders: list[Order],
) -> DailyRevenue | None:
    """Bouw of vul een DailyRevenue voor een dag+locatie vanuit orders.

    Vastloper-vangnet (Sentry 124013381): nooit meer blind creeren. Op basis van
    een bestaande niet-correctie-DR voor (tenant, datum, locatie):
    - geen DR -> create (met IntegrityError-vangnet voor de cron/knop-race);
    - pending/failed -> merge (orders erbij + herberekenen);
    - synced/failed_permanent -> plus-correctie (aparte positieve correctie-DR);
    - onbekende status (incl. "skipped"/"") -> fail-closed overslaan + loggen.
    """
    from orders.models import PickupLocation
    from orders.services.daily_revenue_correction import (
        create_daily_revenue_plus_correction,
        merge_orders_into_daily_revenue,
    )

    order_ids = [o.pk for o in orders]
    lines = (
        OrderLine.objects.filter(order_id__in=order_ids)
        .select_related("product", "product__vat_category")
        .prefetch_related("product__categories")
    )

    if not lines.exists():
        return None

    location = None
    if location_id:
        # tenant-unscoped: location_id uit tenant-gescoopte order
        location = PickupLocation.objects.get(pk=location_id)

    # Lookup-eerst: dekt ook het NULL-locatie-pad (de unieke constraint ziet NULL
    # als distinct, dus daar is de IntegrityError-catch geen vangnet).
    existing = DailyRevenue.objects.filter(
        tenant=tenant, date=target_date, location=location, is_correction=False
    ).first()

    if existing is None:
        try:
            return _create_daily_revenue(tenant, target_date, location, orders, lines)
        except IntegrityError:
            # Race: cron en handmatige knop creeerden tegelijk. Herlees en route.
            existing = DailyRevenue.objects.filter(
                tenant=tenant, date=target_date, location=location, is_correction=False
            ).first()
            if existing is None:
                raise

    from orders.services.accounting_entries import HOLD_FIXED, HOLD_FREE, hold_daily_revenue

    with hold_daily_revenue(existing.pk, tenant.pk) as hold:
        if hold.row is None:
            # Onder het slot blijkt de rij weg (laatste bestelling net geannuleerd): nieuwe rij.
            return _create_daily_revenue(tenant, target_date, location, orders, lines)
        if hold.state == HOLD_FREE:
            return merge_orders_into_daily_revenue(hold.row, orders)
        if hold.state == HOLD_FIXED:
            return create_daily_revenue_plus_correction(hold.row, orders)
        # Onbekende status (incl. de data-waarde "skipped" en de lege string):
        # fail-closed overslaan, orders blijven ongekoppeld (geparkeerde historie).
        logger.warning(
            "daily_revenue_unknown_status_skipped",
            extra={
                "daily_revenue": str(hold.row),
                "status": hold.row.accounting_sync_status,
                "order_count": len(orders),
            },
        )
        return None


def _create_daily_revenue(
    tenant: Tenant,
    target_date: date,
    location: PickupLocation | None,
    orders: list[Order],
    lines: Iterable[OrderLine],
) -> DailyRevenue:
    """Maak een nieuwe niet-correctie-DailyRevenue en koppel de orders.

    De create + order-koppeling staan in een savepoint, zodat een IntegrityError
    (race op de unieke constraint) de buitenste transactie niet breekt en de
    caller veilig kan herlezen.
    """
    lines = list(lines)
    total_excl, total_vat, total_incl, category_agg, base_by_rate, amount_by_rate, payment_split = (
        _aggregate_revenue(orders, lines)
    )
    category_breakdown, vat_breakdown, payment_breakdown = _format_breakdowns(
        category_agg, base_by_rate, amount_by_rate, payment_split
    )
    ledger_vat_breakdown = format_ledger_vat_breakdown(category_agg, base_by_rate, amount_by_rate)
    order_ids = [o.pk for o in orders]

    with transaction.atomic():
        dr = DailyRevenue.objects.create(
            tenant=tenant,
            date=target_date,
            location=location,
            order_count=len(orders),
            total_excl_vat=total_excl,
            lines_excl_vat=lines_excl_total(lines),
            total_vat=total_vat,
            total_incl_vat=total_incl,
            category_breakdown=category_breakdown,
            vat_breakdown=vat_breakdown,
            payment_breakdown=payment_breakdown,
            ledger_vat_breakdown=ledger_vat_breakdown,
        )
        # tenant-unscoped: ids uit tenant-gescoopte orders
        Order.objects.filter(pk__in=order_ids).update(daily_revenue=dr)

    logger.info(
        "DailyRevenue %s aangemaakt: %s orders, €%s incl BTW",
        dr,
        len(orders),
        total_incl,
    )
    return dr


def _get_category_name(line: OrderLine, ledger_cat: str) -> str:
    """Bepaal category naam voor display."""
    if ledger_cat == SHIPPING_LEDGER_CATEGORY:
        return "Verzendkosten"

    if line.product:
        for cat in line.product.categories.order_by("id"):
            if cat.ledger_category == ledger_cat:
                return str(cat.name)

    return "Overig"
