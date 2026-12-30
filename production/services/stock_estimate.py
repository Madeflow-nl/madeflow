"""Schatting van de actuele voorraad per verkoop-maak-artikel.

Levert het lopende voorraad-saldo (gemaakt min verkocht) voor artikelen die
voorraad bijhouden: een recept met ``houd_voorraad`` en ``uitgang=verkoop``, OF een
product met ``Product.houd_voorraad`` (het ingekochte artikel zonder recept).
Hergebruikt dezelfde verkoop-definitie als de massabalans (``REVENUE_STATUSES``);
geen tweede waarheid.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from django.core.exceptions import ValidationError
from django.db.models import Q, Sum, Value
from django.db.models.functions import Coalesce

from core.constants import ORDER_STATUS_COMPLETED, REVENUE_STATUSES
from core.models import Tenant
from core.services.activity_log import log_activity
from orders.models import OrderLine
from production.models import CorrectieRichting, StockCorrection, StockProduction
from production.services.stock_retour import retour_inleg_rijen, retour_venster_filter
from products.models import Product
from recipes.constants import Uitgang

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser, User
    from django.http import HttpRequest

# Terugblik voor de allereerste correctie van een artikel (geen ijkpunt om op te
# ankeren): meerdaagse voorraad past ruim binnen een jaar. COMMIT_5-snapshot
# verfijnt dit venster.
_EERSTE_CORRECTIE_TERUGBLIK = timedelta(days=365)


def bereken_voorraad_saldo(tenant: Tenant, start: date, end: date) -> dict[int, int]:
    """Netto voorraad-saldo per verkoop-maak-artikel over het venster ``[start, end]``.

    Waarheids-contract:

    Unified pool (beslissing 2 jul 2026): er is EEN voorraadpot per
    verkoop-maak-artikel. Alle verkoopkanalen (webshop, afhaal, bezorging EN
    kassa/toonbank) putten uit dezelfde pot; de bakker vult 'm met winkelvoorraad
    (``StockProduction``). Meedoen kan langs twee poorten: een recept dat voorraad
    bijhoudt (``houd_voorraad``) en als verkoop-artikel (``uitgang=verkoop``) is
    ingesteld, OF de product-opt-in ``Product.houd_voorraad`` (ingekocht artikel
    zonder recept); andere producten komen niet in het resultaat voor.

    Saldo per product over het venster = **winkelvoorraad min alle verkoop**:

    - **erbij** = ``StockProduction`` (de batch die de bakker voor de toonbank bakt).
    - **eraf** = alle geregistreerde verkoop-orderregels (``REVENUE_STATUSES``),
      ongeacht kanaal (afhaal/webshop/bezorging/kassa), op ``production_date``.

    LET OP - dit is het saldo (de beweging) over het venster, niet de absolute
    stand. De absolute nu-stand = laatste correctie-ijkpunt (COMMIT_4) plus dit
    saldo sinds die correctie; zonder ijkpunt is ``[start, end]`` het venster.

    Fail-closed: ontbrekende data levert saldo 0 voor een kwalificerend product en
    nooit een crash; een product zonder recept/opt-in valt buiten het resultaat.
    """
    voorraad_product_ids = _voorraad_product_ids(tenant)
    if not voorraad_product_ids:
        return {}
    return _saldo_voor_producten(tenant, voorraad_product_ids, start, end)


def _voorraad_product_ids(tenant: Tenant) -> set[int]:
    """Product-ids van artikelen die voorraad bijhouden (1 query).

    Twee poorten, allebei geldig: de recept-opt-in (een maak-artikel met
    ``houd_voorraad`` en ``uitgang=verkoop``) OF de product-opt-in
    (``Product.houd_voorraad``, ook zonder recept). Die tweede poort haalt het
    ingekochte artikel binnen; de eerste blijft ongewijzigd, zodat bestaande
    maak-artikelen exact hetzelfde blijven doen.
    """
    return set(
        Product.objects.filter(
            Q(houd_voorraad=True) | Q(recipe__houd_voorraad=True, recipe__uitgang=Uitgang.VERKOOP),
            tenant=tenant,
        ).values_list("id", flat=True)
    )


def houdt_voorraad_bij(product: Product) -> bool:
    """Of ``product`` voorraad bijhoudt: product-opt-in OF recept-opt-in.

    Per-product-spiegel van ``_voorraad_product_ids``; één waarheid over "doet dit
    artikel mee", zodat de gate en de buitendeur niet uit de pas lopen.
    """
    if product.houd_voorraad:
        return True
    recipe = product.recipe
    return recipe is not None and recipe.houd_voorraad and recipe.uitgang == Uitgang.VERKOOP


def _saldo_voor_producten(
    tenant: Tenant, product_ids: set[int], start: date, end: date
) -> dict[int, int]:
    """Netto saldo (inleg min verkoop) per product over een VAST venster.

    De venster-telling zonder ijkpunt: twee aggregate-queries voor de hele set,
    nooit per product. Voedt ``bereken_voorraad_saldo`` en de dag-projectie, die
    allebei over een opgegeven periode rekenen. De ijkpunt-gechainde variant is
    ``bulk_voorraad_delen``.
    """
    saldo: dict[int, int] = dict.fromkeys(product_ids, 0)
    retour = retour_inleg_rijen(tenant, retour_venster_filter(product_ids, start, end))
    for rij in (
        StockProduction.objects.filter(
            tenant=tenant, production_date__range=(start, end), product_id__in=product_ids
        )
        .order_by()
        .values("product_id")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
        .union(retour, all=True)
    ):
        saldo[rij["product_id"]] += rij["qty"]
    for rij in (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__production_date__range=(start, end),
            order__status__in=REVENUE_STATUSES,
            product_id__in=product_ids,
        )
        .exclude(order__is_split_parent=True)
        .values("product_id")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
    ):
        saldo[rij["product_id"]] -= rij["qty"]
    return saldo


class Ijkpunt(NamedTuple):
    """De laatste telling van een artikel: waar de teller vandaan verder loopt.

    ``geteld_op`` is het TIJDSTIP van die telling, niet de dag. Dat is nodig omdat
    de teldag zelf halfslachtig is: een verkoop van die dag kan vóór of ná het
    tellen hebben plaatsgevonden, en alleen wat erna kwam mag nog een keer van de
    getelde stand af. ``datum`` None = nooit geteld.
    """

    datum: date | None
    stand: int
    geteld_op: datetime | None


def _laatste_ijkpunten(tenant: Tenant, product_ids: set[int], op_datum: date) -> dict[int, Ijkpunt]:
    """De laatste telling per product t/m ``op_datum``, in 1 query.

    DB-agnostisch gereduceerd: oplopend gesorteerd zodat de laatste schrijving per
    product wint.
    """
    laatste: dict[int, Ijkpunt] = {}
    for row in (
        StockCorrection.objects.filter(
            tenant=tenant,
            product_id__in=product_ids,
            correction_date__lte=op_datum,
        )
        .order_by("product_id", "correction_date", "created_at")
        .values("product_id", "correction_date", "gecorrigeerde_stand", "created_at")
    ):
        laatste[row["product_id"]] = Ijkpunt(
            datum=row["correction_date"],
            stand=int(row["gecorrigeerde_stand"]),
            geteld_op=row["created_at"],
        )
    return laatste


class Venster(NamedTuple):
    """Het reken-venster van EEN familie: vanaf welk ijkpunt, over welke producten."""

    product_ids: list[int]
    ijkpunt: Ijkpunt
    start: date  # eerste dag NA de teldag (of de terugblik zonder telling)


def _inleg_filter(venster: Venster, horizon: date) -> Q:
    """Welke inleg meetelt: alles na de teldag, plus wat er die dag na de telling bij kwam.

    Bakt de bakker bij en telt hij daarna, dan zit die bak al in het getelde
    getal; bakt hij ná de telling, dan komt hij erbij. Het tijdstip beslist.
    """
    na_de_teldag = Q(production_date__range=(venster.start, horizon))
    if venster.ijkpunt.geteld_op is None or venster.ijkpunt.datum is None:
        return na_de_teldag
    return na_de_teldag | Q(
        production_date=venster.ijkpunt.datum,
        created_at__gt=venster.ijkpunt.geteld_op,
    )


def _claim_filter(venster: Venster, horizon: date, *, tel_openstaand_op_teldag: bool) -> Q:
    """Welke claims meetellen, met de teldag als bijzonder geval.

    Na de teldag telt alles. OP de teldag is de vraag: lag dit stuk er nog toen de
    bakker telde? Zo ja, dan zit het in het getelde getal en moet het er nu alsnog
    af. Zo nee, dan was het al weg en zou aftrekken dubbel tellen.

    Er is geen veld dat het vertrekmoment vastlegt, dus het wordt uit drie
    signalen afgeleid; elk ervan betekent "lag er nog toen er geteld werd":

    - besteld NA het teltijdstip (``order_date``);
    - nog niet afgerond, dus er komt nog iemand halen (alleen voor de MUUR: de
      matrix vraagt "wat ligt er" en die stuks liggen er nog);
    - wel afgerond, maar pas bijgewerkt NA de telling (``updated_at``), dus bij het
      tellen lag het er nog.

    Die laatste is de reden dat het afhalen van een pre-order de teller niet meer
    omhoog gooit: zonder hem viel zo'n order door alle mazen en bood de winkel
    hetzelfde mes opnieuw aan. ``updated_at`` verandert ook door andere
    bewerkingen, dus in het grensgeval telt hij te veel mee: dat is de
    fail-closed kant, en die hoort hier.
    """
    na_de_teldag = Q(order__production_date__range=(venster.start, horizon))
    if venster.ijkpunt.geteld_op is None or venster.ijkpunt.datum is None:
        return na_de_teldag

    geteld_op = venster.ijkpunt.geteld_op
    op_de_teldag = Q(order__production_date=venster.ijkpunt.datum)
    lag_er_nog = Q(order__order_date__gt=geteld_op) | Q(order__updated_at__gt=geteld_op)
    if tel_openstaand_op_teldag:
        lag_er_nog |= ~Q(order__status=ORDER_STATUS_COMPLETED)
    return na_de_teldag | (op_de_teldag & lag_er_nog)


def _som_per_familie(
    rijen: Any, venster_per_root: dict[int, Venster], veld: str = "product_id"
) -> dict[int, int]:
    """Tel de per-product-aggregaten op tot een getal per familie (de root)."""
    root_van_product = {
        pid: root for root, venster in venster_per_root.items() for pid in venster.product_ids
    }
    totaal: dict[int, int] = dict.fromkeys(venster_per_root, 0)
    for rij in rijen:
        root = root_van_product.get(rij[veld])
        if root is not None:
            totaal[root] += rij["qty"]
    return totaal


class Voorraaddelen(NamedTuple):
    """De stand van een familie, opgesplitst in de twee helften van het cap-contract.

    ``beschikbaar_gemaakt`` = ijkpunt plus inleg sinds dat ijkpunt: alles wat er
    voor dit artikel op de plank is gelegd. ``geclaimd`` = de stuks die er sinds
    datzelfde ijkpunt op vastgelegd zijn. Het verschil is de stand.
    """

    beschikbaar_gemaakt: int
    geclaimd: int


def bulk_voorraad_delen(
    tenant: Tenant,
    families: dict[int, list[int]],
    op_datum: date,
    *,
    tot: date | None = None,
    statuses: Sequence[str] = REVENUE_STATUSES,
    tel_openstaand_op_teldag: bool = False,
) -> dict[int, Voorraaddelen]:
    """Ijkpunt-gechainde stand per POT, in helften, in een vast aantal queries.

    ``families`` mapt een pot-sleutel (een product-id) op de product-ids die uit
    die pot putten. Sinds 28 sep 2026 is elk product zijn eigen pot, ook een
    variant, dus alle aanroepers geven ``{pid: [pid]}`` (zie
    ``docs/features/voorraad-ingekochte-artikelen.md`` "Voorraad per variant").

    Waarheids-contract: een pot heeft EEN ijkpunt, dat van de sleutel; de
    beweging sinds dat ijkpunt telt over de ids in de pot. Twee ankers in
    dezelfde pot optellen zou dubbel tellen (bugfix ``1e8bc4adb``).

    ``tot`` is het einde van het reken-venster; standaard ``op_datum`` ("wat ligt
    er nu"). De cap-laag geeft hier een datum ver in de toekomst mee, want een
    bestelling voor volgende week claimt het artikel nu al. Het ANKER blijft t/m
    ``op_datum`` liggen: een telling van morgen mag de stand van nu niet bepalen.

    Query-budget: drie queries, ongeacht het aantal producten EN het aantal
    verschillende teldatums. De per-pot-vensters gaan als OR-condities in
    dezelfde query mee. Zo blijft het publieke catalogus-endpoint O(1) in het
    aantal producten (Tripwire query-explosie).
    """
    if not families:
        return {}
    horizon = tot if tot is not None else op_datum
    alle_ids = {pid for ids in families.values() for pid in ids}

    ijkpunten = _laatste_ijkpunten(tenant, alle_ids, op_datum)
    leeg = Ijkpunt(datum=None, stand=0, geteld_op=None)
    venster_per_root: dict[int, Venster] = {}
    for root, ids in families.items():
        ijkpunt = ijkpunten.get(root, leeg)
        start = (
            op_datum - _EERSTE_CORRECTIE_TERUGBLIK
            if ijkpunt.datum is None
            else ijkpunt.datum + timedelta(days=1)
        )
        venster_per_root[root] = Venster(product_ids=ids, ijkpunt=ijkpunt, start=start)

    inleg_q = Q()
    retour_q = Q()
    claim_q = Q()
    for venster in venster_per_root.values():
        ids = venster.product_ids
        inleg_q |= Q(product_id__in=ids) & _inleg_filter(venster, horizon)
        retour_q |= retour_venster_filter(
            ids, venster.start, horizon, venster.ijkpunt.datum, venster.ijkpunt.geteld_op
        )
        claim_q |= Q(product_id__in=ids) & _claim_filter(
            venster, horizon, tel_openstaand_op_teldag=tel_openstaand_op_teldag
        )

    # Retour terug in de verkoop telt als inleg; UNION ALL houdt het op drie queries.
    inleg_rijen = (
        StockProduction.objects.filter(inleg_q, tenant=tenant)
        .order_by()
        .values("product_id")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
        .union(retour_inleg_rijen(tenant, retour_q), all=True)
    )
    claim_rijen = (
        OrderLine.objects.filter(
            claim_q,
            order__tenant=tenant,
            order__status__in=statuses,
        )
        .exclude(order__is_split_parent=True)
        .values("product_id")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
    )

    inleg = _som_per_familie(inleg_rijen, venster_per_root)
    geclaimd = _som_per_familie(claim_rijen, venster_per_root)
    return {
        root: Voorraaddelen(
            beschikbaar_gemaakt=venster.ijkpunt.stand + inleg[root],
            geclaimd=geclaimd[root],
        )
        for root, venster in venster_per_root.items()
    }


def bulk_nu_stand(tenant: Tenant, op_datum: date) -> dict[int, int]:
    """Absolute nu-stand op ``op_datum`` voor ALLE artikelen die voorraad bijhouden.

    Dit is de matrix-vraag: "wat ligt er nu", dus REVENUE-statussen, een venster
    dat op vandaag stopt, en elk product als eigen familie (de matrix toont een rij
    per artikel, niet per pot).
    """
    delen = bulk_voorraad_delen(
        tenant, {pid: [pid] for pid in _voorraad_product_ids(tenant)}, op_datum
    )
    return {pid: deel.beschikbaar_gemaakt - deel.geclaimd for pid, deel in delen.items()}


def geschatte_stand_op(tenant: Tenant, product: Product, op_datum: date) -> int:
    """Server-berekende geschatte stand van ``product`` op ``op_datum``.

    Dunne laag over ``bulk_voorraad_delen`` voor een enkel product, zodat het
    losse pad en het bulk-pad per definitie hetzelfde getal geven. Ijkpunt-chaining
    en de teldag-regel zitten daar; hier staat alleen de vertaling naar een
    familie van een.
    """
    delen = bulk_voorraad_delen(tenant, {product.pk: [product.pk]}, op_datum)
    deel = delen[product.pk]
    return deel.beschikbaar_gemaakt - deel.geclaimd


def boek_voorraad_correctie(
    *,
    tenant: Tenant,
    product: Product,
    correction_date: date,
    gecorrigeerde_stand: int,
    actor: AbstractBaseUser | AnonymousUser | None,
    note: str = "",
    request: HttpRequest | None = None,
) -> StockCorrection:
    """Boek een voorraad-correctie en leg het verschil vast (fail-closed vangnet).

    Waarheids-contract:

    Het verschil = ``gecorrigeerde_stand`` min de server-berekende geschatte stand
    (``geschatte_stand_op``, nooit client-vertrouwd). Omlaag = **derving**, omhoog =
    **bijgemaakt**, gelijk = **geen** wijziging. Boekt nooit grondstofverbruik (dat
    blijft de massabalans, via recept-explosie); dit is een artikel-niveau-boeking.
    Walk-in/toonbankverkoop is al van de schatting afgetrokken (COMMIT_3) en valt
    dus niet nog eens als derving.

    Fail-closed: dit is het vangnet voor callers die de Form-voordeur overslaan. Een
    product dat geen voorraad bijhoudt (geen product-opt-in EN geen voorraad-recept)
    wordt geweigerd met ``ValidationError``, zodat er nooit een correctie op een
    niet-voorraad-artikel landt. Bij een ingekocht artikel zonder recept blijft de
    ``recipe``-snapshot leeg. ``log_activity`` registreert de gebruikersactie.
    """
    if not houdt_voorraad_bij(product):
        raise ValidationError("Dit artikel houdt geen voorraad bij; correctie geweigerd.")
    recipe = product.recipe

    geschatte_stand = geschatte_stand_op(tenant, product, correction_date)
    verschil = gecorrigeerde_stand - geschatte_stand
    if verschil < 0:
        richting = CorrectieRichting.DERVING
    elif verschil > 0:
        richting = CorrectieRichting.BIJGEMAAKT
    else:
        richting = CorrectieRichting.GEEN

    correctie = StockCorrection.objects.create(
        tenant=tenant,
        product=product,
        recipe=recipe,
        correction_date=correction_date,
        geschatte_stand=geschatte_stand,
        gecorrigeerde_stand=gecorrigeerde_stand,
        verschil=verschil,
        richting=richting,
        note=note,
        actor=cast("User | None", actor if (actor and actor.is_authenticated) else None),
    )

    log_activity(
        tenant=tenant,
        actor=actor,
        action="voorraad_gecorrigeerd",
        target_type="stock_correction",
        target_id=correctie.pk,
        target_label=f"{product.name}: {geschatte_stand} -> {gecorrigeerde_stand} ({richting})",
        request=request,
    )
    return correctie


@dataclass(frozen=True)
class DagProjectie:
    """Verwachte voorraad-eindstand op een dag (projectie vooruit vanaf vandaag)."""

    dag: date
    beschikbaar: int  # nu-stand + cumulatieve geplande productie t/m deze dag
    verkoop: int  # cumulatieve verwachte verkoop t/m deze dag
    eindstand: int  # beschikbaar - verkoop
    tekort: bool  # eindstand < 0


def bereken_dag_projectie(
    tenant: Tenant, product: Product, dagen: Sequence[date], vandaag: date
) -> dict[date, DagProjectie]:
    """Lopend voorraad-saldo per dag, geprojecteerd vooruit over ECHTE kalendertijd.

    Waarheids-contract:

    NU = ``vandaag`` = de enige stand die we echt weten (``geschatte_stand_op``).
    Elke latere dag is een projectie: startstand + geplande productie
    (``StockProduction``) min verwachte verkoop (alle REVENUE-orderregels, unified
    pool), cumulatief opgeteld over ELKE kalenderdag van vandaag+1 tot de doeldag.

    Reken-venster != toon-venster: de som loopt altijd over echte tijd, ongeacht
    welke dagen in ``dagen`` staan. Een losse-dag-selectie levert daarom exact
    hetzelfde getal als de volle week voor diezelfde dag (de tussenliggende dagen
    zitten onzichtbaar in de som). Dagen op of voor ``vandaag`` krijgen de nu-stand
    (geen projectie terug in de tijd).

    Toekomstige kassa/walk-in is NIET als verkoop meegeteld (nog niet gebeurd, en
    de walk-in-verwachting zit al impliciet in wat de bakker extra inplant via
    ``StockProduction``). Vandaag's kassa zit al in de nu-stand, dus die wordt niet
    dubbel geteld: de projectie-beweging start pas op vandaag+1.

    Tekort-vlag = eindstand < 0. Levert een dict alleen voor de gevraagde ``dagen``.
    """
    if not dagen:
        return {}

    nu = geschatte_stand_op(tenant, product, vandaag)
    horizon = max(dagen)

    productie_per_dag: dict[date, int] = defaultdict(int)
    verkoop_per_dag: dict[date, int] = defaultdict(int)

    if horizon > vandaag:
        venster = (vandaag + timedelta(days=1), horizon)
        for row in (
            StockProduction.objects.filter(
                tenant=tenant, product=product, production_date__range=venster
            )
            .values("production_date")
            .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
        ):
            productie_per_dag[row["production_date"]] += row["qty"]

        for row in (
            OrderLine.objects.filter(
                order__tenant=tenant,
                order__production_date__range=venster,
                order__status__in=REVENUE_STATUSES,
                product=product,
            )
            .exclude(order__is_split_parent=True)
            .values("order__production_date")
            .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
        ):
            verkoop_per_dag[row["order__production_date"]] += row["qty"]

    gevraagd = set(dagen)
    resultaat: dict[date, DagProjectie] = {}
    cum_productie = 0
    cum_verkoop = 0

    # Dagen op/voor vandaag: geen projectie, de nu-stand geldt.
    for dag in gevraagd:
        if dag <= vandaag:
            resultaat[dag] = DagProjectie(
                dag=dag, beschikbaar=nu, verkoop=0, eindstand=nu, tekort=nu < 0
            )

    # Loop elke kalenderdag vanaf vandaag+1 tot horizon; cumuleer over echte tijd.
    dag = vandaag + timedelta(days=1)
    while dag <= horizon:
        cum_productie += productie_per_dag.get(dag, 0)
        cum_verkoop += verkoop_per_dag.get(dag, 0)
        if dag in gevraagd:
            beschikbaar = nu + cum_productie
            eindstand = beschikbaar - cum_verkoop
            resultaat[dag] = DagProjectie(
                dag=dag,
                beschikbaar=beschikbaar,
                verkoop=cum_verkoop,
                eindstand=eindstand,
                tekort=eindstand < 0,
            )
        dag += timedelta(days=1)

    return resultaat


def bulk_dag_projectie(
    tenant: Tenant, dagen: Sequence[date], vandaag: date
) -> dict[int, dict[date, DagProjectie]]:
    """Per-dag-projectie voor ALLE verkoop-maak-artikelen in begrensde queries.

    Zelfde uitkomst als ``bereken_dag_projectie`` per product, maar zonder N+1: de
    nu-standen komen uit ``bulk_nu_stand`` en de per-dag productie/verkoop worden in
    twee aggregate-queries opgehaald (gegroepeerd op product + dag), niet per rij.
    Reken-venster != toon-venster geldt net zo: de som loopt over echte kalendertijd.
    """
    if not dagen:
        return {}
    product_ids = _voorraad_product_ids(tenant)
    if not product_ids:
        return {}

    nu_per_product = bulk_nu_stand(tenant, vandaag)
    horizon = max(dagen)

    productie: dict[int, dict[date, int]] = {}
    verkoop: dict[int, dict[date, int]] = {}

    if horizon > vandaag:
        venster = (vandaag + timedelta(days=1), horizon)
        for row in (
            StockProduction.objects.filter(
                tenant=tenant, product_id__in=product_ids, production_date__range=venster
            )
            .values("product_id", "production_date")
            .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
        ):
            productie.setdefault(row["product_id"], {})[row["production_date"]] = row["qty"]

        for row in (
            OrderLine.objects.filter(
                order__tenant=tenant,
                order__production_date__range=venster,
                order__status__in=REVENUE_STATUSES,
                product_id__in=product_ids,
            )
            .exclude(order__is_split_parent=True)
            .values("product_id", "order__production_date")
            .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
        ):
            verkoop.setdefault(row["product_id"], {})[row["order__production_date"]] = row["qty"]

    gevraagd = set(dagen)
    resultaat: dict[int, dict[date, DagProjectie]] = {}

    for pid in product_ids:
        nu = int(nu_per_product.get(pid, 0))
        prod_map = productie.get(pid, {})
        verk_map = verkoop.get(pid, {})
        per_dag: dict[date, DagProjectie] = {}

        for dag in gevraagd:
            if dag <= vandaag:
                per_dag[dag] = DagProjectie(
                    dag=dag, beschikbaar=nu, verkoop=0, eindstand=nu, tekort=nu < 0
                )

        cum_productie = 0
        cum_verkoop = 0
        dag = vandaag + timedelta(days=1)
        while dag <= horizon:
            cum_productie += prod_map.get(dag, 0)
            cum_verkoop += verk_map.get(dag, 0)
            if dag in gevraagd:
                beschikbaar = nu + cum_productie
                eindstand = beschikbaar - cum_verkoop
                per_dag[dag] = DagProjectie(
                    dag=dag,
                    beschikbaar=beschikbaar,
                    verkoop=cum_verkoop,
                    eindstand=eindstand,
                    tekort=eindstand < 0,
                )
            dag += timedelta(days=1)

        resultaat[pid] = per_dag

    return resultaat
