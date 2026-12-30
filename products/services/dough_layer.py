"""De deegpot als extra plafond-laag in de beschikbaarheids-engine.

De andere lagen rekenen in stuks van een product. De pot rekent in grammen deeg
die meerdere producten delen. Deze module vertaalt het een naar het ander, zodat
``_layers_for_root`` er een gewone laag bij krijgt en ``_min_available``
ongewijzigd blijft.

**Het vak is een volgorde, geen plafond** (productowner, 10 dec 2026). Tot dan gold
"zachte schotten" (beslissing 8): zolang een product nog in zijn eigen vak zat,
was dat vak het plafond, en pas daarna mocht het lenen. Dat gaf bij pot 6
Kerststol-deeg "nog 10" aan wie 40 medium wilde, terwijl twee bestellingen van
10 en 28, of een wijziging van 10 naar 38, wel door kwamen. Nu is het voor elke
klant::

    beschikbaar = pot_rest = max(0, kilo's - verbruik - vastgehouden deeg)

De verdeling in ``dough_allocation`` rekent nog wel, maar begrenst niets meer.
Een pot zonder vakken (de Kerststol-pot) is daarmee de gewone pot; daar is geen
eigen schakelaar voor nodig. De prijs: de getallen van de leden samen kunnen
boven de pot uitkomen, want ze delen dezelfde vrije ruimte. De muur bij het
afrekenen grendelt op de pot en houdt het fysieke maximum.

**Het venster telt op de echte afhaaldagen**, niet op het bereik ertussen. Bakt
woensdag voor donderdag en zaterdag, terwijl vrijdag uit een andere bak komt,
dan mag die vrijdag niet meegeteld worden. Het bereik ``start..end`` gaat wel
mee in het laag-tuple, want het edit-pad van ``_min_available`` werkt daarop; bij
zo'n venster met een gat is die aftrek iets ruimer dan strikt nodig.

**De extra-rij telt mee.** Wat de bakker in de productiematrix als extra
(winkelvoorraad) invult komt uit dezelfde pot en telt dus als verbruik, net als
een bestelling (``dough_stock``). De toonbankverkoop komt fysiek uit die extra
en telt daarom bewust niet nog een keer mee.

**Vastgehouden deeg gaat eraf.** Wat een andere klant op dit moment in zijn
afrekenscherm heeft staan, is er al af (``dough_hold``, beslissing 11). De eigen
sessie telt nooit tegen zichzelf.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from django.db.models import Q, Sum

from orders.models import OrderLine
from products.models import DoughPoolMember
from products.services import leescache
from products.services.capacity_counting import COUNTABLE_STATUSES, countable_product_ids
from products.services.dough_breakdown import PoolDetail, pool_detail_from
from products.services.dough_hold import held_per_dag
from products.services.dough_stock import stock_pieces_per_pickup_date
from products.services.dough_weight import dough_grams_for_members
from products.services.dough_window import window_for, windows_for

_GRAMS_PER_KILO = Decimal("1000")

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.models import Tenant
    from products.models import DoughPool, Product
    from products.services.dough_window import DoughWindow

LAYER_KIND = "pool"


def active_pool_id_for(root: Product, tenant: Tenant) -> int | None:
    """De actieve pot waar dit product lid van is, of None.

    Beantwoordt bewust niet of die pot vandaag bakt. Het reserveer-pad heeft
    twee dingen nodig voordat het een datum kent: mag het snelpad hier langs, en
    op welke rij moet de grendel. Beide vragen zijn fail-closed: bij een
    lidmaatschap gaat de volledige check draaien, en die bepaalt daarna zelf of
    er voor deze dag een venster is.
    """
    if not tenant.dough_pool_enabled:
        return None
    pool_id: int | None = leescache.onthouden(
        ("pot_id", tenant.pk, root.pk),
        lambda: (
            DoughPoolMember.objects.for_tenant(tenant)
            .filter(product=root, pool__is_active=True)
            .values_list("pool_id", flat=True)
            .first()
        ),
    )
    return pool_id


class Verbruik(NamedTuple):
    """Verbruikt deeg, twee keer opgeteld omdat er twee vragen zijn.

    ``per_lid`` voedt de zachte schotten: hoeveel heeft dit product van zijn
    eigen vak op. ``per_dag`` voedt de vrije ruimte in de bak, die cumulatief
    gerekend moet worden zodra een dag deeg uit meerdere bakken krijgt.

    ``extra_grams`` is het deel van dat verbruik dat uit de extra-rijen komt,
    over alle leden en alle dagen van het venster samen. De teller heeft het niet
    nodig, de modal wel: die toont besteld en extra apart, en zou ze anders een
    tweede keer moeten tellen. Het bulk-pad laat het op nul, want daar vraagt
    niemand ernaar.
    """

    per_lid: dict[int, Decimal]
    per_dag: dict[datetime.date, Decimal]
    extra_grams: Decimal = Decimal(0)


def _consumed_grams(
    members: Sequence[DoughPoolMember],
    grams_per_piece: dict[int, Decimal],
    dates: Sequence[datetime.date],
    tenant: Tenant,
) -> Verbruik:
    """Verbruikt deeg op *dates*, per lid en per dag, in gram.

    Telt per lid het product zelf plus zijn varianten, net als de andere lagen,
    en spiegelt de fulfilment-structuur van ``capacity_counting``: een order telt
    op ``pickup_date`` of op ``delivery_date``. Toonbankverkoop heeft geen van
    beide en telt dus niet mee uit de pot (beslissing 5).

    De extra-rijen uit de productiematrix tellen er bovenop mee, op hun
    afhaaldag (``dough_stock``); dat is het deeg dat de bakker voor de winkel
    apart zet.
    """
    ids_per_lid = {
        member.product_id: countable_product_ids(member.product)
        for member in members
        if member.product_id in grams_per_piece
    }
    alle_ids = [pk for ids in ids_per_lid.values() for pk in ids]
    if not alle_ids or not dates:
        return Verbruik(per_lid=dict.fromkeys(ids_per_lid, Decimal(0)), per_dag={})

    lid_van_product = {pk: lid_id for lid_id, ids in ids_per_lid.items() for pk in ids}
    rows = _bestel_rijen_op(alle_ids, dates, tenant)

    per_lid = dict.fromkeys(ids_per_lid, Decimal(0))
    per_dag: dict[datetime.date, Decimal] = {}
    for product_id, afhaal, bezorg, totaal in rows:
        lid_id = lid_van_product[product_id]
        gram = Decimal(totaal or 0) * grams_per_piece[lid_id]
        per_lid[lid_id] += gram
        dag = afhaal or bezorg
        if dag is None:
            continue  # kan niet: het filter eist een afhaal- of bezorgdag
        per_dag[dag] = per_dag.get(dag, Decimal(0)) + gram

    extra_grams = Decimal(0)
    for (product_id, dag), aantal in stock_pieces_per_pickup_date(tenant, alle_ids, dates).items():
        lid_id = lid_van_product[product_id]
        gram = Decimal(aantal) * grams_per_piece[lid_id]
        per_lid[lid_id] += gram
        per_dag[dag] = per_dag.get(dag, Decimal(0)) + gram
        extra_grams += gram
    return Verbruik(per_lid=per_lid, per_dag=per_dag, extra_grams=extra_grams)


def _bestel_rijen_op(
    product_ids: list[int], dates: Sequence[datetime.date], tenant: Tenant
) -> list[tuple[int, datetime.date | None, datetime.date | None, int]]:
    """Orderregels per (product, afhaaldag, bezorgdag) met een van *dates*, gesommeerd.

    Uit de leescache als de voorspelling loopt en die de dagen dekt; anders een query.
    """
    cache = leescache.actief()
    if cache is not None and cache.dekt(tenant, dates):
        dagen = set(dates)
        return [
            (pk, afhaal, bezorg, aantal)
            for pk, rijen in cache.bestel_rijen(product_ids).items()
            for afhaal, bezorg, aantal in rijen
            if afhaal in dagen or bezorg in dagen
        ]
    return list(
        OrderLine.objects.filter(
            Q(order__pickup_date__in=dates) | Q(order__delivery_date__in=dates),
            product_id__in=product_ids,
            order__tenant=tenant,
            order__status__in=COUNTABLE_STATUSES,
            # Een split-parent is audit-spoor, alleen zijn kinderen tellen
            # (docs/reference/ORDER_SPLIT_INVARIANTS.md).
            order__is_split_parent=False,
        )
        .values("product_id", "order__pickup_date", "order__delivery_date")
        .annotate(total=Sum("quantity"))
        .values_list("product_id", "order__pickup_date", "order__delivery_date", "total")
    )


def vrije_grammen(
    window: DoughWindow, per_dag: dict[datetime.date, Decimal], vanaf: datetime.date
) -> Decimal:
    """Wat er op *vanaf* nog uit de bakken kan, in gram.

    Een order gaat naar EEN bak, en welke bepaalt hoeveel er op de andere dagen
    overblijft. Wat er al verkocht is wordt daarom eerst toegewezen, en wel aan
    de bak met de SMALSTE dagenlijst die die dag bedient. Dat is de bak die voor
    de minste andere dagen bruikbaar is, dus die het minst in de weg zit; bij
    geneste schema's (de bijbak bedient een deel van de dagen van de bak waarop
    hij aanvult) geeft die volgorde altijd de beste uitkomst.

    Zonder die toewijzing zou een zondagorder de zaterdagverkoop blokkeren
    terwijl hij net zo goed uit de zaterdagbak kan komen, en die bak op zaterdag
    nog niet eens bestond.
    """
    rest = {bak.date: bak.grams for bak in window.bakken}
    smalst_eerst = sorted(
        window.bakken, key=lambda bak: (len(bak.pickup_dates), -bak.date.toordinal())
    )

    for dag in sorted(window.pickup_dates):
        openstaand = per_dag.get(dag, Decimal(0))
        for bak in smalst_eerst:
            if openstaand <= 0:
                break
            if dag not in bak.pickup_dates:
                continue
            uit_deze = min(openstaand, rest[bak.date])
            rest[bak.date] -= uit_deze
            openstaand -= uit_deze

    return sum(
        (rest[bak.date] for bak in window.bakken if vanaf in bak.pickup_dates),
        Decimal(0),
    )


def _members_and_grams(
    pool_id: int, tenant: Tenant
) -> tuple[list[DoughPoolMember], dict[int, Decimal]]:
    """De leden van een pot met hun deeggewicht per stuk, in gram.

    Een product zonder gewicht ontbreekt in de dict: dat is een inrichtingsfout
    en geen gewicht van nul, en de callers behandelen het als zodanig.
    """

    def _laad() -> tuple[list[DoughPoolMember], dict[int, Decimal]]:
        members = list(
            DoughPoolMember.objects.for_tenant(tenant)
            .filter(pool_id=pool_id)
            .select_related(
                "product", "product__recipe", "product__tenant", "product__recipe__tenant"
            )
        )
        return members, dough_grams_for_members(members).grams

    return leescache.onthouden(("leden", tenant.pk, pool_id), _laad)


class EigenBijdrage(NamedTuple):
    """Wat de order die bewerkt wordt zelf al in deze pot heeft staan.

    Het edit-pad geeft dit mee: dat deeg komt vrij zodra de order opnieuw
    getoetst wordt, want anders zou een wijziging van zes naar zes zichzelf
    tegenkomen.
    """

    date: datetime.date
    qty_per_root: dict[int, int]


def _zonder_eigen(
    verbruik: Verbruik,
    grams_per_piece: dict[int, Decimal],
    eigen: EigenBijdrage | None,
    pickup_dates: tuple[datetime.date, ...],
) -> Verbruik:
    """Het verbruik met de eigen bijdrage van de bewerkte order eruit.

    Bewust op de DAG waar die order nu staat, en niet als optelling bij de vrije
    ruimte achteraf. Sinds een afhaaldag deeg uit meerdere bakken kan krijgen
    bepaalt de toewijzing welke bak dat deeg terugkrijgt: een order die op
    vrijdag stond geeft vrijdagdeeg terug, en dat bedient zaterdag misschien
    helemaal niet. Er achteraf bij optellen zou die kilo's overal laten gelden en
    een verplaatsing goedkeuren die niet past.

    Staat de order op een dag buiten dit venster, dan komt hier niets vrij en
    blijft het verbruik wat het was.
    """
    if eigen is None or eigen.date not in pickup_dates:
        return verbruik

    per_lid = dict(verbruik.per_lid)
    totaal = Decimal(0)
    for product_id, grams in grams_per_piece.items():
        eigen_grammen = grams * Decimal(eigen.qty_per_root.get(product_id, 0))
        if not eigen_grammen:
            continue
        per_lid[product_id] = max(Decimal(0), per_lid.get(product_id, Decimal(0)) - eigen_grammen)
        totaal += eigen_grammen
    if not totaal:
        return verbruik

    per_dag = dict(verbruik.per_dag)
    per_dag[eigen.date] = max(Decimal(0), per_dag.get(eigen.date, Decimal(0)) - totaal)
    return verbruik._replace(per_lid=per_lid, per_dag=per_dag)


def _met_holds(
    verbruik: Verbruik,
    tenant: Tenant,
    pool_id: int,
    pickup_dates: tuple[datetime.date, ...],
    session_key: str | None,
) -> Verbruik:
    """Tel het vastgehouden deeg mee als verbruik op zijn eigen afhaaldag.

    Zo wijst dezelfde rekening als bij echte bestellingen de hold aan een bak
    toe. Er als plat getal van de vrije ruimte aftrekken zou een claim op zondag
    ook de zaterdagteller laten zakken, terwijl de bijbak van zaterdag daar niets
    mee te maken heeft.
    """
    holds = held_per_dag(tenant, pool_id, pickup_dates, session_key)
    if not holds:
        return verbruik
    per_dag = dict(verbruik.per_dag)
    for dag, grammen in holds.items():
        per_dag[dag] = per_dag.get(dag, Decimal(0)) + grammen
    return verbruik._replace(per_dag=per_dag)


class PoolState(NamedTuple):
    """Wat er op een afhaaldag nog in de pot zit, en wat een stuk kost.

    ``remaining_grams`` is de vrije ruimte van de POT als geheel: de kilo's van
    de bak min wat alle leden samen al besteld hebben. Bewust zonder de zachte
    schotten erin, want die verdelen alleen wie waar eerst recht op heeft. Voor
    de vraag "past deze hele bestelling nog in de bak" telt de fysieke ruimte, en
    die is voor alle leden dezelfde.
    """

    pool_id: int
    pool_name: str
    remaining_grams: Decimal
    grams_per_piece: dict[int, Decimal]
    # De afhaaldagen die uit deze bak komen. Het edit-pad heeft ze nodig: alleen
    # als de order op een van die dagen staat, komt zijn deeg vrij bij een
    # hertoets.
    pickup_dates: tuple[datetime.date, ...]


def pool_state_for(
    pool: DoughPool,
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    include_holds: bool = False,
    eigen: EigenBijdrage | None = None,
) -> PoolState | None:
    """De vrije ruimte in *pool* op *pickup_date*, of None als de pot niet meedoet.

    None betekent hetzelfde als bij de laag: de vlag staat uit, de pot bakt niet
    voor deze dag, of er valt niets te wegen. Geen plafond dus, geen plafond van
    nul.

    Vastgehouden deeg telt hier standaard NIET mee: deze staat voedt de
    groepstoets bij het afrekenen en bewerken, en dat is een muur. Een hold is
    advies; zou hij hier meetellen, dan kon iemand die niets koopt de verkoop
    stilleggen.
    """
    if not tenant.dough_pool_enabled:
        return None

    window = window_for(pool, pickup_date)
    if window is None:
        return None

    members, grams_per_piece = _members_and_grams(window.pool_id, tenant)
    if not grams_per_piece:
        return None

    verbruik = _zonder_eigen(
        _consumed_grams(members, grams_per_piece, window.pickup_dates, tenant),
        grams_per_piece,
        eigen,
        window.pickup_dates,
    )
    if include_holds:
        verbruik = _met_holds(verbruik, tenant, window.pool_id, window.pickup_dates, session_key)
    remaining = max(Decimal(0), vrije_grammen(window, verbruik.per_dag, pickup_date))
    return PoolState(
        pool_id=window.pool_id,
        pool_name=pool.name,
        remaining_grams=remaining,
        grams_per_piece=grams_per_piece,
        pickup_dates=window.pickup_dates,
    )


def vak_als_plafond_for(customer: object | None) -> bool:
    """Geldt het eigen vak als plafond voor deze klant?

    Sinds 10 dec 2026 maakt het antwoord voor de pot niet meer uit: het vak is
    voor iedereen een volgorde (zie de moduledocstring). De vlag reist nog mee
    door de beschikbaarheidsfuncties; opruimen is een apart wachtrij-item.

    Retail (en gasten): ja, de vakken beschermen de webshop-mix. Wholesale en
    horeca: nee, het vak is een ondergrens en de vrije bak het plafond; de
    bakker kent die klanten en hun uitschieters (een herberg die twaalf
    broodjes wil) horen gewoon te kunnen zolang er deeg is.
    """
    if customer is None:
        return True
    category = getattr(customer, "price_category", None)
    if category is None:
        return True
    return bool(getattr(category, "slug", "retail") == "retail")


def _available_grams(vrij: Decimal) -> Decimal:
    """Wat een product nog mag: de vrije pot, voor elke klant.

    Het vak (``dough_allocation``) is sinds 10 dec 2026 een volgorde en geen
    plafond meer (productowner, keuze 1a uit het onderzoek naar pot 6 Kerststol-deeg).
    Als plafond liet het een enkele grote bestelling niet lenen ("nog 10" bij
    40), terwijl dezelfde klant met twee bestellingen of via "wijzigen" wel
    alles kreeg; teller, muur en bewerk-pad rekenden elk anders. Nu rekenen ze
    alle drie op de pot, en dat is ook wat B2B altijd al zag.

    *vrij* is wat er nog uit de bakken kan (``vrije_grammen``): het verbruik en
    het deeg dat andere klanten op dit moment vasthouden zitten er al in.
    """
    return max(Decimal(0), vrij)


def dough_pool_layer(
    root: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    include_holds: bool = True,
    eigen: EigenBijdrage | None = None,
    vak_als_plafond: bool = True,
) -> tuple[str, int, int, datetime.date, datetime.date] | None:
    """De pool-laag voor dit product, of None als de pot niet meedoet.

    None betekent geen plafond uit de pot: de vlag staat uit, het product zit in
    geen enkele pot, de pot is niet ingericht voor deze dag, of het product is
    niet te wegen. In al die gevallen blijven de bestaande lagen wat ze waren.

    *session_key* houdt de eigen hold buiten de aftrek; zonder sleutel telt alle
    vastgehouden deeg mee.

    ``include_holds=False`` laat vastgehouden deeg buiten beschouwing. Dat is de
    stand voor de MUUR bij het indienen, en het is hetzelfde onderscheid als bij
    de tijdsblokken: een hold is advies, geen feit. Telt hij mee in de muur, dan
    kan iemand die niets koopt de verkoop stilleggen door deeg vast te houden.
    De teller trekt hem wel af (beslissing 11): een klant hoort geen getal te
    zien dat een ander op dat moment in handen heeft.
    """
    resultaat = pool_layer_with_detail(
        root,
        pickup_date,
        tenant,
        session_key,
        include_holds=include_holds,
        eigen=eigen,
        vak_als_plafond=vak_als_plafond,
    )
    return None if resultaat is None else resultaat.layer


class PoolLayerDetail(NamedTuple):
    """De pool-laag plus de rij die de limieten-modal ervan toont."""

    layer: tuple[str, int, int, datetime.date, datetime.date]
    detail: PoolDetail


def pool_layer_with_detail(
    root: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    include_holds: bool = True,
    eigen: EigenBijdrage | None = None,
    vak_als_plafond: bool = True,
) -> PoolLayerDetail | None:
    """Dezelfde laag als ``dough_pool_layer``, met het pot-detail erbij.

    Waarheids-contract: de laag is byte voor byte die van ``dough_pool_layer``
    (die functie is een wrapper hierop), en het detail komt uit exact dezelfde
    berekening. Er is dus geen tweede telling die uit de pas kan lopen, en het
    kost geen extra query. None betekent hetzelfde als daar: geen plafond uit de
    pot.
    """
    del vak_als_plafond  # het vak begrenst niet meer (10 dec 2026), zie de moduledocstring
    if not tenant.dough_pool_enabled:
        return None

    lidmaatschap = leescache.onthouden(
        ("lidmaatschap", tenant.pk, root.pk),
        lambda: (
            DoughPoolMember.objects.for_tenant(tenant)
            .filter(product=root, pool__is_active=True)
            .select_related("pool", "product", "product__recipe")
            .first()
        ),
    )
    if lidmaatschap is None:
        return None

    window = window_for(lidmaatschap.pool, pickup_date)
    if window is None:
        return None

    members, grams_per_piece = _members_and_grams(window.pool_id, tenant)
    if root.pk not in grams_per_piece:
        # Onweegbaar product: een inrichtingsfout, geen plafond van nul. De
        # backoffice meldt het; hier zou nul betekenen dat de bakker het
        # ongemerkt niet meer verkoopt.
        return None

    verbruik = _zonder_eigen(
        _consumed_grams(members, grams_per_piece, window.pickup_dates, tenant),
        grams_per_piece,
        eigen,
        window.pickup_dates,
    )
    consumed = verbruik.per_lid
    # De rij van de modal toont het ECHTE verbruik: vastgehouden deeg is advies
    # van tien minuten en hoort niet als besteld op het scherm. De vrije ruimte
    # eronder telt de holds wel mee, net als de teller in de webshop.
    zonder_holds = verbruik

    if include_holds:
        verbruik = _met_holds(verbruik, tenant, window.pool_id, window.pickup_dates, session_key)
    vrij = vrije_grammen(window, verbruik.per_dag, pickup_date)
    beschikbaar = _available_grams(vrij)
    stuks_beschikbaar = int(beschikbaar / grams_per_piece[root.pk])

    # Het contract is (capaciteit - besteld); de engine trekt zelf af, en het
    # edit-pad mag ``besteld`` verlagen. Daarom besteld apart en de capaciteit
    # als de som, in plaats van het verschil alvast uit te rekenen.
    eigen_stuks = int(consumed.get(root.pk, Decimal(0)) / grams_per_piece[root.pk])
    return PoolLayerDetail(
        layer=(
            LAYER_KIND,
            stuks_beschikbaar + eigen_stuks,
            eigen_stuks,
            window.start,
            window.end,
        ),
        detail=pool_detail_from(
            window,
            lidmaatschap.pool.name,
            sum(zonder_holds.per_dag.values(), Decimal(0)),
            zonder_holds.extra_grams,
            vrij,
            gram_per_stuk=grams_per_piece[root.pk],
        ),
    )


def _bulk_variant_ids(lid_ids: Sequence[int]) -> dict[int, list[int]]:
    """Per lid zijn eigen id plus dat van zijn niet-gearchiveerde varianten.

    De losse ``countable_product_ids`` doet dit met een query per product; in de
    webshop-lijst zou dat meeschalen met het aantal producten in de pot.
    """
    per_lid: dict[int, list[int]] = {pk: [pk] for pk in lid_ids}
    from products.models import Product as _Product

    rijen = _Product.objects.filter(parent_id__in=lid_ids, is_archived=False).values_list(
        "pk", "parent_id"
    )
    for variant_pk, parent_id in rijen:
        per_lid[parent_id].append(variant_pk)
    return per_lid


def _bulk_consumed_grams(
    leden_per_pot: dict[int, list[DoughPoolMember]],
    grams_per_piece: dict[int, Decimal],
    vensters: dict[int, DoughWindow],
    tenant: Tenant,
) -> dict[int, Verbruik]:
    """Verbruikt deeg per pot, per lid en per dag, in gram, in een query.

    De datum gaat mee uit de database in plaats van per pot te filteren: elke
    pot heeft zijn eigen afhaaldagen, en zonder die kolom zou er een query per
    pot nodig zijn.
    """
    alle_lid_ids = [
        lid.product_id
        for leden in leden_per_pot.values()
        for lid in leden
        if lid.product_id in grams_per_piece
    ]
    leeg: dict[int, Verbruik] = {
        pool_id: Verbruik(
            per_lid={lid.product_id: Decimal(0) for lid in leden},
            per_dag={},
        )
        for pool_id, leden in leden_per_pot.items()
    }
    if not alle_lid_ids:
        return leeg

    ids_per_lid = _bulk_variant_ids(alle_lid_ids)
    lid_voor_product = {pk: lid_id for lid_id, ids in ids_per_lid.items() for pk in ids}
    alle_dates = {dag for venster in vensters.values() for dag in venster.pickup_dates}
    if not alle_dates:
        return leeg

    rijen = (
        OrderLine.objects.filter(
            Q(order__pickup_date__in=alle_dates) | Q(order__delivery_date__in=alle_dates),
            product_id__in=list(lid_voor_product),
            order__tenant=tenant,
            order__status__in=COUNTABLE_STATUSES,
            order__is_split_parent=False,
        )
        .values("product_id", "order__pickup_date", "order__delivery_date")
        .annotate(total=Sum("quantity"))
    )

    stuks: dict[tuple[int, datetime.date], int] = {}
    for rij in rijen:
        lid_id = lid_voor_product[rij["product_id"]]
        dag = rij["order__pickup_date"] or rij["order__delivery_date"]
        stuks[(lid_id, dag)] = stuks.get((lid_id, dag), 0) + (rij["total"] or 0)

    # De extra-rijen van alle potten in een keer, net als de bestellingen.
    for (product_id, dag), aantal in stock_pieces_per_pickup_date(
        tenant, list(lid_voor_product), sorted(alle_dates)
    ).items():
        lid_id = lid_voor_product[product_id]
        stuks[(lid_id, dag)] = stuks.get((lid_id, dag), 0) + aantal

    for pool_id, leden in leden_per_pot.items():
        venster = vensters.get(pool_id)
        if venster is not None:
            _tel_verbruik_op(leeg[pool_id], leden, grams_per_piece, venster, stuks)
    return leeg


def _tel_verbruik_op(
    verbruik: Verbruik,
    leden: list[DoughPoolMember],
    grams_per_piece: dict[int, Decimal],
    venster: DoughWindow,
    stuks: dict[tuple[int, datetime.date], int],
) -> None:
    """Zet de gevonden stuks om naar grammen, per lid en per dag."""
    for lid in leden:
        gram_per_stuk = grams_per_piece.get(lid.product_id)
        if gram_per_stuk is None:
            continue
        for dag in venster.pickup_dates:
            aantal = stuks.get((lid.product_id, dag), 0)
            if not aantal:
                continue
            gram = Decimal(aantal) * gram_per_stuk
            verbruik.per_lid[lid.product_id] += gram
            verbruik.per_dag[dag] = verbruik.per_dag.get(dag, Decimal(0)) + gram


class PoolLayer(NamedTuple):
    """De pool-laag van een product plus waar hij vandaan komt.

    De laag alleen is genoeg voor de engine. De webshop heeft meer nodig: hij
    moet kunnen uitrekenen wat er van de bak overblijft zodra de klant andere
    producten uit diezelfde bak in zijn mandje legt, en daarvoor zijn het
    pot-id, het gewicht per stuk en de vrije ruimte nodig.
    """

    layer: tuple[str, int, int]
    pool_id: int
    grams_per_piece: Decimal
    free_grams: Decimal


def bulk_dough_pool_layers(
    roots: Sequence[Product],
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    vak_als_plafond: bool = True,
) -> dict[int, PoolLayer]:
    """De pool-laag per root voor een hele lijst, in een vast aantal queries.

    Waarheids-contract: dezelfde laag als ``dough_pool_layer`` per product, maar
    het aantal queries hangt af van het aantal POTTEN en niet van het aantal
    producten. De webshop-lijst kan anders niet zonder N+1 op een publiek
    endpoint. Roots zonder pot, zonder venster of zonder deeggewicht ontbreken in
    de uitkomst; dat betekent geen plafond uit de pot.
    """
    del vak_als_plafond  # het vak begrenst niet meer (10 dec 2026), zie de moduledocstring
    if not tenant.dough_pool_enabled or not roots:
        return {}

    lidmaatschappen = list(
        DoughPoolMember.objects.for_tenant(tenant)
        .filter(product__in=[root.pk for root in roots], pool__is_active=True)
        .select_related("pool")
    )
    if not lidmaatschappen:
        return {}

    pot_per_root = {lid.product_id: lid.pool for lid in lidmaatschappen}
    potten = {pool.pk: pool for pool in pot_per_root.values()}
    vensters = windows_for(potten.values(), pickup_date)
    if not vensters:
        return {}

    alle_leden = list(
        DoughPoolMember.objects.for_tenant(tenant)
        .filter(pool_id__in=vensters.keys())
        .select_related("product", "product__recipe", "product__tenant", "product__recipe__tenant")
    )
    leden_per_pot: dict[int, list[DoughPoolMember]] = {pool_id: [] for pool_id in vensters}
    for lid in alle_leden:
        leden_per_pot[lid.pool_id].append(lid)

    grams_per_piece = dough_grams_for_members(alle_leden).grams
    verbruik = _bulk_consumed_grams(leden_per_pot, grams_per_piece, vensters, tenant)

    lagen: dict[int, PoolLayer] = {}
    for pool_id, venster in vensters.items():
        leden = leden_per_pot[pool_id]
        met_holds = _met_holds(
            verbruik[pool_id], tenant, pool_id, venster.pickup_dates, session_key
        )
        vrij = max(Decimal(0), vrije_grammen(venster, met_holds.per_dag, pickup_date))
        for lid in leden:
            gram_per_stuk = grams_per_piece.get(lid.product_id)
            if gram_per_stuk is None or lid.product_id not in pot_per_root:
                continue
            beschikbaar = _available_grams(vrij)
            eigen_stuks = int(
                verbruik[pool_id].per_lid.get(lid.product_id, Decimal(0)) / gram_per_stuk
            )
            lagen[lid.product_id] = PoolLayer(
                layer=(
                    LAYER_KIND,
                    int(beschikbaar / gram_per_stuk) + eigen_stuks,
                    eigen_stuks,
                ),
                pool_id=pool_id,
                grams_per_piece=gram_per_stuk,
                free_grams=vrij,
            )
    return lagen
