"""Capacity-delta-check voor het edit-pad.

`_validate_capacity_delta` is de tegenhanger van `_validate_capacity` uit
`order_create.py`: bij een edit telt de eigen order al mee in
`get_ordered_quantity` (status processing), dus moet zijn bijdrage worden
afgetrokken vóór de cap-vergelijking. Anders zou een no-op-wijziging
(5 → 5 broden) onterecht falen op cap.

Bij datum-shift wordt de eigen bijdrage NIET afgetrokken op de nieuwe datum
(eigen order zit daar nog niet) - de helper detecteert dit en zet `same_date`
op False.

Sinds de deegpot doet dit pad ook de groepstoets per pot, met dezelfde
eigen-bijdrage-correctie: anders zou een bewerking van zes naar zes zichzelf
tegenkomen, en zou een bakker via dit scherm langs het enige plafond komen dat
in kilo's rekent.

Geëxtracted uit `order_edit.py` in COMMIT_10 om het file-size-budget van
`order_edit.py` te respecteren (<400 regels).
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.services.dough_pool_grouping import pool_groups, pool_shortages
from products.services.capacity_counting import COUNTABLE_STATUSES
from products.services.dough_layer import vak_als_plafond_for
from products.services.stock_layer import aantallen_per_pot, voorraad_tekorten

if TYPE_CHECKING:
    from orders.models import Order
    from products.models import Product


def _products_by_id(
    new_lines: list[tuple[int, int]], current_lines: list[Any]
) -> dict[int, Product]:
    """De producten uit de nieuwe en de huidige regels, in een query."""
    from products.models import Product

    ids = {pid for pid, _ in new_lines} | {line.product_id for line in current_lines}
    # tenant-unscoped: ids uit order.lines + form-gevalideerde new_lines
    return {p.pk: p for p in Product.objects.filter(pk__in=ids).select_related("parent")}


def _qty_per_root(
    new_lines: list[tuple[int, int]], products: dict[int, Product]
) -> dict[int, tuple[Product, int]]:
    """De gewenste eindstaat, opgeteld per capacity-root (parent bij varianten)."""
    per_root: dict[int, tuple[Product, int]] = {}
    for pid, qty in new_lines:
        prod = products.get(pid)
        if prod is None:
            continue
        root = prod.capacity_root
        eerder = per_root.get(root.pk)
        per_root[root.pk] = (root, (eerder[1] if eerder else 0) + qty)
    return per_root


def _own_qty_per_root(current_lines: list[Any], products: dict[int, Product]) -> dict[int, int]:
    """Wat deze order op dit moment zelf per capacity-root claimt.

    Die bijdrage wordt straks afgetrokken van elke laag waarvan het venster de
    huidige order-datum bevat; bij een datum-verschuiving naar buiten dat venster
    telt hij daar dus niet als "al gereserveerd".
    """
    per_root: dict[int, int] = {}
    for line in current_lines:
        if line.product_id is None:
            continue  # vrije regel: geen product, telt niet mee in product-capaciteit
        prod = products.get(line.product_id)
        if prod is None:
            continue
        root_pk = prod.capacity_root.pk
        per_root[root_pk] = per_root.get(root_pk, 0) + line.quantity
    return per_root


def _per_pot(
    new_lines: list[tuple[int, int]], current_lines: list[Any], products: dict[int, Product]
) -> tuple[dict[int, tuple[Product, int]], dict[int, int]]:
    """De gewenste eindstaat en de eigen bijdrage, per voorraadpot (het product zelf).

    De voorraad telt per product (een variant is een eigen pot), de andere lagen
    per root. De eigen bijdrage komt bij de voorraad altijd terug: zijn venster is
    onbegrensd.
    """
    nieuw = aantallen_per_pot((products[pid], qty) for pid, qty in new_lines if pid in products)
    oud = aantallen_per_pot(
        (products[line.product_id], line.quantity)
        for line in current_lines
        if line.product_id in products
    )
    return nieuw, {pk: qty for pk, (_product, qty) in oud.items()}


def _niet_gegroeid(
    nieuw: dict[int, tuple[Product, int]], eigen: dict[int, int], *, telt_mee: bool
) -> set[int]:
    """De sleutels (root of pot) waar de order niet meer vraagt dan hij al had.

    Zo'n regel claimt niets nieuws: de order hield die stuks al vast, ook als de
    dag intussen uitverkocht is of de bakker de limiet onder de bestellingen heeft
    gezet (daglimiet 0 voor de feestdagen). Zonder deze uitzondering zat een klant
    met een kerstkrans vast, ook als hij alleen zijn brood ophoogde (19 dec 2026).

    Alleen voor een order die zelf meetelt in de bezetting (``COUNTABLE_STATUSES``):
    een mislukte betaling houdt niets vast, dus die krijgt geen vrijbrief.
    """
    if not telt_mee:
        return set()
    return {pk for pk, (_product, qty) in nieuw.items() if qty <= eigen.get(pk, 0)}


def _root_tekorten(
    order: Order,
    new_qty_per_root: dict[int, tuple[Product, int]],
    own_old_per_root: dict[int, int],
    effective_date: date,
    *,
    overslaan_pot: set[int],
    vrijgesteld: set[int],
) -> list[tuple[int, str, int, int]]:
    """``(product_id, naam, gevraagd, beschikbaar)`` per root die niet meer past.

    Alle lagen van de root via de engine, met de eigen order-bijdrage eruit.
    Roots in ``overslaan_pot`` slaan de deegpot over: die is als groep getoetst.
    Roots in ``vrijgesteld`` groeien niet op dezelfde dag en worden niet getoetst.
    """
    from products.services.availability import get_effective_available

    tekorten: list[tuple[int, str, int, int]] = []
    for root_pk, (root_product, requested) in sorted(new_qty_per_root.items()):
        if root_pk in vrijgesteld:
            continue
        available = get_effective_available(
            root_product,
            effective_date,
            order.tenant,
            vak_als_plafond=vak_als_plafond_for(order.customer),
            exclude_qty=own_old_per_root.get(root_pk, 0),
            exclude_date=order.fulfilment_date,
            include_pool=root_pk not in overslaan_pot,
        )
        if available is not None and requested > available:
            tekorten.append((root_product.pk, root_product.name, requested, available))
    return tekorten


def validate_capacity_delta(
    order: Order,
    new_lines: list[tuple[int, int]],
    new_pickup_date: date | None = None,
) -> None:
    """Capacity-check op edit-pad zonder dubbeltelling van eigen order-bijdrage.

    `new_lines` is een lijst van `(product_id, quantity)`-tuples die de gewenste
    eindstaat van de order beschrijft. `new_pickup_date` is optioneel; bij None
    wordt `order.fulfilment_date` gebruikt (afhaal- of bezorgdatum; bezorg-orders
    delen dezelfde productie-cap, alleen counter-orders slaan de check over).

    Waarheids-contract: deze functie bewaakt de PRODUCTIE-cap, niet de verkoop.
    Ligt de effectieve datum vandaag of eerder, dan is de productie al geweest en
    slaat de check over (directe verkoop uit voorraad). Het create-pad houdt zijn
    harde muur; daar is een nieuwe order wel een nieuwe productieclaim.

    Logica per `capacity_root` (parent voor variants):
    - Effectieve datum = new_pickup_date of order.fulfilment_date; vandaag of
      eerder = geen cap-check (productie is geweest)
    - own_old = som van eigen order-lines op deze root, ALLEEN als datum gelijk
      blijft (bij datum-shift staat eigen order op oude datum, dus telt niet
      mee in `get_ordered_quantity` op nieuwe datum)
    - available = capacity - (total_ordered - own_old)
    - requested = som new_lines op deze root
    - Bij `requested > available`: ValueError met details per root.
    - Uitzondering: `requested <= own_old` (de regel groeit niet, zelfde dag) geeft
      nooit een fout, ook niet als de dag intussen vol of op 0 gezet is.
    - De voorraad telt per product (een variant is een eigen pot), via
      `voorraad_tekorten`; zijn eigen bijdrage komt altijd terug.
    """
    effective_date = new_pickup_date or order.fulfilment_date
    if effective_date is None:
        return  # counter-order: geen fulfilment-datum, dus geen cap-check
    # Vandaag of eerder: de productie is al geweest, het brood ligt er. De cap is
    # een PRODUCTIE-planningslimiet ("hoeveel kunnen we nog vooruit inplannen om te
    # bakken"), geen verkooplimiet - directe verkoop uit bestaande voorraad
    # verlaagt de bakcapaciteit niet. Daarom telt een edit op een order voor
    # vandaag niet tegen de cap (kassa-balieverkoop, afhaal-edit, backoffice-edit
    # van een vandaag-order).
    #
    # Bewust DATUM-gebaseerd en niet aanroeper-gebaseerd: de kassa-paden kennen
    # geen datumgrens (`kassa/services/upsell.py`, `kassa/services/afhaal_edit.py`
    # pakken elke pickup-order), dus een "kassa slaat de cap over"-vlag zou een
    # toekomstige order laten lekken. Het create-pad
    # (`order_create.py::_validate_capacity`) krijgt deze carve-out NIET: een
    # nieuwe order is een nieuwe productieclaim.
    #
    # De VOORRAAD blijft wel gelden. Dat argument gaat namelijk over bakcapaciteit,
    # en dat is iets anders dan stuks op de plank: een broodmes ligt er maar een
    # keer, ook als de bakdag al geweest is. Dit pad is bovendien voor de klant
    # bereikbaar (`shop/views/order_edit.py`), dus zonder deze uitzondering kon een
    # klant zijn order voor vandaag ophogen tot voorbij wat er ligt.
    alleen_fysiek = effective_date <= timezone.localdate()

    tenant = order.tenant
    current_lines = list(order.lines.all())
    products = _products_by_id(new_lines, current_lines)
    new_qty_per_root = _qty_per_root(new_lines, products)
    own_old_per_root = _own_qty_per_root(current_lines, products)
    new_qty_per_pot, own_old_per_pot = _per_pot(new_lines, current_lines, products)

    # Wat niet groeit, claimt niets nieuws en geeft dus nooit een capaciteitsfout.
    # Per root alleen op dezelfde dag: bij een datumwissel is elke regel een nieuwe
    # claim op de nieuwe dag. De voorraad heeft geen dag; zijn eigen bijdrage komt
    # altijd terug (zie voorraad_tekorten), dus daar telt alleen het aantal.
    # De deegpot kent deze regel al zelf (_eigen_grammen_terug).
    telt_mee = order.status in COUNTABLE_STATUSES
    roots_vrij = (
        _niet_gegroeid(new_qty_per_root, own_old_per_root, telt_mee=telt_mee)
        if effective_date == order.fulfilment_date
        else set()
    )
    potten_vrij = _niet_gegroeid(new_qty_per_pot, own_old_per_pot, telt_mee=telt_mee)
    # De voorraadmuur van het hoofdproduct zelf toetst alleen de engine per root
    # (voorraad_tekorten slaat roots over). Blijft de rootsom gelijk terwijl er van
    # een variant naar het hoofdproduct wordt geschoven, dan groeit die pot wel:
    # dan geen vrijstelling voor de root (koude blik 19 dec 2026).
    roots_vrij = {pk for pk in roots_vrij if pk not in new_qty_per_pot or pk in potten_vrij}

    problems: list[CapacityProblem] = []
    fragments: list[str] = []
    # Zelfde fragmenten voor de backoffice, maar een pot-tekort noemt daar de pot.
    bakker_fragments: list[str] = []

    # Eerst de potten als geheel, net als bij het aanmaken: producten die elk
    # apart passen kunnen samen niet in de bak. Zonder deze toets kan een bakker
    # via het bewerk-scherm alsnog over de kilo's heen, precies het gat waarvoor
    # de pot bestaat. De transactie is er voor de grendel op de pot-rij.
    # Hier telt de pot vanaf EEN lid, anders dan bij het aanmaken: de order geeft
    # zelf deeg terug, en dat van andere regels uit dezelfde bak komt ook vrij.
    # De pot-groepstoets hoort bij de planning: hij vraagt of er nog deeg te
    # verdelen is. Voor een order van vandaag of eerder valt hij weg, net als de
    # cap-lagen; alleen de voorraad blijft dan over.
    pool_groepen = (
        {} if alleen_fysiek else pool_groups(list(new_qty_per_root.values()), tenant, minimaal=1)
    )
    # Producten waarvan de pot als geheel getoetst wordt, slaan die laag in hun
    # eigen check over: een per-product-aftrek kent alleen zijn eigen regels en
    # zou de bakker onterecht tegenhouden. Precies een toets per pot.
    in_een_getoetste_pot = {root.pk for leden in pool_groepen.values() for root, _qty in leden}

    # Een transactie om ALLE toetsen heen zodra er een pot meedoet, net als bij
    # het aanmaken: de grendel op de pot-rij moet blijven staan tot de hele
    # bewerking getoetst is. Sloot hij eerder, dan leest een gelijktijdige
    # bewerking dezelfde vrije kilo's en gaan ze er samen overheen.
    with transaction.atomic() if pool_groepen else nullcontext():
        if pool_groepen:
            pot_problemen = pool_shortages(
                pool_groepen,
                effective_date,
                tenant,
                own_qty_per_root=own_old_per_root,
                own_date=order.fulfilment_date,
            )
            problems.extend(pot_problemen)
            fragments.extend(probleem.melding for probleem in pot_problemen)
            bakker_fragments.extend(probleem.bakker_melding for probleem in pot_problemen)

        # Alleen-fysiek is de hot path van de kassa (elke toevoeging aan de balie
        # loopt hier langs), en dan is de voorraad de enige laag die telt. Die
        # standen komen daarom in EEN keer binnen (voorraad_tekorten, bulk): per
        # product zou dit get_effective_available zijn, en dat is het losse pad
        # met een query-paar per artikel. Buiten alleen-fysiek toetst de engine de
        # voorraad van een root zelf al; dan resteren alleen de varianten.
        tekorten = (
            []
            if alleen_fysiek  # vandaag: de planning is weggestreept, alleen de voorraad telt
            else _root_tekorten(
                order,
                new_qty_per_root,
                own_old_per_root,
                effective_date,
                overslaan_pot=in_een_getoetste_pot,
                vrijgesteld=roots_vrij,
            )
        )
        tekorten.extend(
            (t.product.pk, t.naam, t.gevraagd, t.beschikbaar)
            for t in voorraad_tekorten(
                new_qty_per_pot, tenant, eigen=own_old_per_pot, ook_roots=alleen_fysiek
            )
            if t.product.pk not in potten_vrij
        )
        for product_pk, naam, requested, available in tekorten:
            problems.append(
                CapacityProblem(
                    product_id=product_pk,
                    product_name=naam,
                    requested=requested,
                    available=available,
                    fulfilment_date=effective_date,
                )
            )
            # Legacy-fragment (bewust ook "nog 0 beschikbaar" bij 0, geen
            # uitverkocht-variant): str() blijft identiek voor alle callers.
            fragment = f"{naam} - nog {available} beschikbaar (gevraagd: {requested})"
            fragments.append(fragment)
            bakker_fragments.append(fragment)
    if problems:
        detail = ". ".join(fragments)
        raise CapacityError(
            problems,
            message=f"Wijziging niet mogelijk: {detail}.",
            bakker_message=f"Wijziging niet mogelijk: {'. '.join(bakker_fragments)}.",
            wijziging=True,
        )
