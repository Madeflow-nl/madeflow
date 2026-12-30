"""Deeg tien minuten vasthouden terwijl een klant afrekent.

Zonder dit kan een klant die net op "afrekenen" heeft geklikt alsnog nul te
horen krijgen omdat iemand anders in die halve minuut de laatste kilo's uit de
bak koopt. Hetzelfde probleem dat de tijdsblokken al hebben, met hetzelfde
antwoord: een zachte reservering in de cache die na tien minuten vanzelf
vervalt (``orders/services/slot_hold.py``, dezelfde vervaltijd, dezelfde
index-set om te kunnen tellen zonder dat de cache-backend sleutels kan scannen).

**Waar het afwijkt van de tijdsblokken.** Een blok is een plek: wie eerst is,
heeft hem, en de eerste claim wint atomisch via ``cache.add``. Deeg is een
hoeveelheid: dezelfde sessie kan er meer of minder van willen zodra het mandje
verandert, dus een claim schrijft het huidige aantal grammen (``cache.set``) in
plaats van een plek te bezetten. Er is geen wedloop om die sleutel, want elke
sessie schrijft alleen zijn eigen.

**Vastgehouden deeg gaat van de zichtbare teller af** (beslissing 11). Een
klant die een getal ziet dat een ander op dat moment vasthoudt, krijgt bij het
afrekenen alsnog nee, en dat is erger dan een teller die bij drukte tien
minuten lager staat. De prijs staat in de feature-doc: het getal kan zakken en
weer stijgen.

**De eigen sessie telt nooit tegen zichzelf.** Wie de teller opvraagt terwijl
hij zelf deeg vasthoudt, moet zijn eigen claim niet als blokkade zien; anders
zou een klant zijn eigen bestelling niet meer af kunnen ronden.

**Afhaken hoeft niet opgeruimd te worden.** Een klant die het venster sluit
laat zijn hold staan; de vervaltijd ruimt hem op. Dat is precies waarom er een
vervaltijd is en geen administratie.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import uuid4

from django.core.cache import cache

from core.services.ip_bucket import ip_bucket

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.models import Tenant

DOUGH_HOLD_TTL_SECONDS = 600  # tien minuten, dezelfde norm als de tijdsblokken
# Hoeveel van de pot een vasthouder hooguit vasthoudt, en alle vasthouders vanaf
# hetzelfde IP samen (BakteamROOD okt 2026, B7; besluit 2a). Zonder grens
# hield een mandje met veel stuks de hele pot vast en zakte de teller voor
# iedereen naar nul, en elk anoniem verzoek is een nieuwe vasthouder.
HOLDER_SHARE = Decimal("0.25")
IP_SHARE = Decimal("0.5")
_IP_PREFIX = "dough_hold2_ip"
# Onder welke naam de identiteit van de vasthouder in de sessie staat.
HOLDER_SESSION_KEY = "dough_holder_id"
# v2: de sleutel draagt sinds de meerdere-bakken-ronde de AFHAALdag. Een oude
# sleutel met een bakdatum erin zou anders als afhaaldatum gelezen worden.
_KEY_PREFIX = "dough_hold2"
_INDEX_PREFIX = "dough_hold2_index"


def holder_id(session: Any) -> str:
    """Stabiele identiteit van wie het deeg vasthoudt.

    Bewust NIET de sessie-sleutel. Die wisselt zodra een klant midden in het
    afrekenen inlogt (Django vernieuwt hem dan), en zijn eigen claim van een
    minuut eerder telde daarna niet meer als "van hemzelf": zijn teller stond
    tien minuten te laag door zijn eigen mandje. De sessie-DATA overleeft die
    wissel wel, dus daar staat de identiteit in.

    Een bezoeker die geen cookie bewaart krijgt elke keer een verse identiteit.
    Dat kan niet anders zonder hem te herkennen, en de vervaltijd plus de grens
    op de bak houden de schade klein.
    """
    bestaand = session.get(HOLDER_SESSION_KEY)
    if bestaand:
        return str(bestaand)
    nieuw = uuid4().hex
    session[HOLDER_SESSION_KEY] = nieuw
    return nieuw


def bestaande_holder_id(session: Any) -> str | None:
    """De holder-identiteit als deze bezoeker er al een heeft, anders None.

    Voor de lezende kant (catalogus, datumcheck): wie nog nooit deeg vasthield,
    heeft niets om van zijn eigen teller af te houden. Anders dan ``holder_id``
    schrijft dit niets in de sessie, zodat een gewone GET geen sessie aanmaakt.
    """
    bestaand = session.get(HOLDER_SESSION_KEY)
    return str(bestaand) if bestaand else None


def _scope(tenant_id: int, pool_id: int, pickup_date: datetime.date) -> str:
    """Stabiele scope-string voor (bakkerij, pot, afhaaldag).

    De AFHAALdag en niet de bakdag. Een klant kiest een afhaaldag; welke bak dat
    deeg levert bepaalt de toewijzing, en die kan per dag anders uitpakken zodra
    een groep uit meerdere bakken bestaat. Zetten we de hold onder de bakdag, dan
    zitten claims voor zaterdag en zondag in dezelfde emmer en laat een
    zondag-mandje de zaterdagteller zakken. Onder de afhaaldag telt de hold mee
    als verbruik op zijn eigen dag, en wijst dezelfde rekening als bij een echte
    bestelling hem aan de juiste bak toe.

    Het tenant-id staat vooraan zodat holds tussen bakkerijen nooit lekken.
    """
    return f"{tenant_id}:{pool_id}:{pickup_date.isoformat()}"


def _hold_key(tenant_id: int, pool_id: int, pickup_date: datetime.date, session_key: str) -> str:
    return f"{_KEY_PREFIX}:{_scope(tenant_id, pool_id, pickup_date)}:{session_key}"


def _index_key(tenant_id: int, pool_id: int, pickup_date: datetime.date) -> str:
    return f"{_INDEX_PREFIX}:{_scope(tenant_id, pool_id, pickup_date)}"


def _index_add(tenant_id: int, pool_id: int, pickup_date: datetime.date, session_key: str) -> None:
    key = _index_key(tenant_id, pool_id, pickup_date)
    sessions: set[str] = set(cache.get(key) or set())
    sessions.add(session_key)
    cache.set(key, sessions, timeout=DOUGH_HOLD_TTL_SECONDS)


def _index_remove(
    tenant_id: int, pool_id: int, pickup_date: datetime.date, session_key: str
) -> None:
    key = _index_key(tenant_id, pool_id, pickup_date)
    sessions: set[str] = set(cache.get(key) or set())
    sessions.discard(session_key)
    if sessions:
        cache.set(key, sessions, timeout=DOUGH_HOLD_TTL_SECONDS)
    else:
        cache.delete(key)


def hold_dough(
    tenant: Tenant,
    pool_id: int,
    pickup_date: datetime.date,
    session_key: str,
    grams: Decimal,
) -> None:
    """Houd *grams* deeg vast voor deze sessie, of geef het vrij bij nul of minder.

    Opnieuw aanroepen overschrijft het aantal en ververst de vervaltijd; dat is
    tegelijk de heartbeat en de manier om een gewijzigd mandje te volgen. De
    waarde gaat als tekst de cache in, zodat elke backend hem teruggeeft zoals
    hij erin ging.
    """
    # audit: geen gebruikersactie - een vluchtige cache-reservering van tien
    # minuten, geen instelling of status die een bakker later terug wil zien.
    if grams <= 0:
        release_dough(tenant, pool_id, pickup_date, session_key)
        return
    cache.set(
        _hold_key(tenant.pk, pool_id, pickup_date, session_key),
        str(grams),
        timeout=DOUGH_HOLD_TTL_SECONDS,
    )
    _index_add(tenant.pk, pool_id, pickup_date, session_key)


def release_dough(
    tenant: Tenant, pool_id: int, pickup_date: datetime.date, session_key: str
) -> None:
    """Geef het vastgehouden deeg van deze sessie vrij (bestelling rond of afgebroken)."""
    # audit: geen gebruikersactie - spiegelbeeld van hold_dough, zelfde reden.
    cache.delete(_hold_key(tenant.pk, pool_id, pickup_date, session_key))
    _index_remove(tenant.pk, pool_id, pickup_date, session_key)


def held_per_dag(
    tenant: Tenant,
    pool_id: int,
    pickup_dates: Sequence[datetime.date],
    exclude_session: str | None = None,
) -> dict[datetime.date, Decimal]:
    """Wat er per afhaaldag vastgehouden wordt, in gram.

    Waarheids-contract: telt alleen holds die nog leven; verlopen sessies worden
    en passant uit de index gehaald. Met *exclude_session* telt de eigen claim
    niet mee, zodat een klant zijn eigen bestelling nooit blokkeert. Dagen zonder
    hold komen niet in de uitkomst voor.

    Per dag en niet als een som, zodat de rekening de holds net zo aan een bak
    toewijst als echte bestellingen. Een som over de hele groep zou een claim op
    zondag ook van de zaterdag af laten gaan.
    """
    per_dag: dict[datetime.date, Decimal] = {}
    for dag in pickup_dates:
        grammen = _held_op_dag(tenant, pool_id, dag, exclude_session)
        if grammen:
            per_dag[dag] = grammen
    return per_dag


def _held_op_dag(
    tenant: Tenant,
    pool_id: int,
    pickup_date: datetime.date,
    exclude_session: str | None,
) -> Decimal:
    """Het vastgehouden deeg op een enkele afhaaldag."""
    # audit: geen gebruikersactie - een leesfunctie; het enige dat hij schrijft
    # is het opruimen van verlopen sessies uit zijn eigen index.
    index_key = _index_key(tenant.pk, pool_id, pickup_date)
    sessions: set[str] = set(cache.get(index_key) or set())
    if not sessions:
        return Decimal(0)

    totaal = Decimal(0)
    verlopen: set[str] = set()
    for session_key in sessions:
        waarde = cache.get(_hold_key(tenant.pk, pool_id, pickup_date, session_key))
        if waarde is None:
            verlopen.add(session_key)
            continue
        if session_key == exclude_session:
            continue
        totaal += Decimal(str(waarde))

    if verlopen:
        resterend = sessions - verlopen
        if resterend:
            cache.set(index_key, resterend, timeout=DOUGH_HOLD_TTL_SECONDS)
        else:
            cache.delete(index_key)
    return totaal


class CartDoughClaim(NamedTuple):
    """Het deeg dat een mandje uit een bak nodig heeft, klaar om vast te houden."""

    pool_id: int
    pickup_date: datetime.date
    grams: Decimal


def dough_for_cart(
    tenant: Tenant,
    pickup_date: datetime.date,
    items: Sequence[tuple[int, int]],
) -> list[CartDoughClaim]:
    """Vertaal een mandje naar het benodigde deeg per pot.

    *items* zijn ``(product_id, aantal)``-paren zoals de klant ze in zijn mandje
    heeft. Het GEWICHT komt hier vandaan en niet van de klant: die stuurt alleen
    wat hij wil kopen, anders kan hij zijn eigen deegverbruik laag houden.

    Waarheids-contract: leeg zolang de vlag uit staat, het mandje niets uit een
    pot bevat, of de bak op die dag niet bakt. Producten die niet te wegen zijn
    tellen niet mee; dat is een inrichtingsfout die de backoffice meldt, geen
    gewicht van nul. Varianten tellen op hun capacity-root, net als overal.
    """
    if not tenant.dough_pool_enabled or not items:
        return []

    from products.models import DoughPoolMember, Product
    from products.services.dough_weight import dough_grams_for_members
    from products.services.dough_window import windows_for

    gevraagd: dict[int, int] = {}
    for product_id, aantal in items:
        if aantal > 0:
            gevraagd[product_id] = gevraagd.get(product_id, 0) + aantal
    if not gevraagd:
        return []

    producten = Product.objects.for_tenant(tenant).filter(pk__in=gevraagd).select_related("parent")
    per_root: dict[int, int] = {}
    for product in producten:
        root_pk = product.capacity_root.pk
        per_root[root_pk] = per_root.get(root_pk, 0) + gevraagd[product.pk]
    if not per_root:
        return []

    leden = list(
        DoughPoolMember.objects.for_tenant(tenant)
        .filter(product_id__in=per_root, pool__is_active=True)
        .select_related(
            "pool", "product", "product__recipe", "product__tenant", "product__recipe__tenant"
        )
    )
    if not leden:
        return []

    grammen = dough_grams_for_members(leden).grams
    vensters = windows_for({lid.pool for lid in leden}, pickup_date)

    per_pot: dict[int, Decimal] = {}
    for lid in leden:
        gram_per_stuk = grammen.get(lid.product_id)
        if gram_per_stuk is None or lid.pool_id not in vensters:
            continue
        nodig = gram_per_stuk * Decimal(per_root[lid.product_id])
        per_pot[lid.pool_id] = per_pot.get(lid.pool_id, Decimal(0)) + nodig

    return [
        CartDoughClaim(pool_id=pool_id, pickup_date=pickup_date, grams=grams)
        for pool_id, grams in sorted(per_pot.items())
    ]


def hold_cart_dough(
    tenant: Tenant,
    pickup_date: datetime.date,
    session_key: str,
    items: Sequence[tuple[int, int]],
    client_ip: str | None = None,
) -> list[CartDoughClaim]:
    """Houd het deeg van dit mandje vast; geeft terug wat er vastgehouden is.

    Opnieuw aanroepen volgt een gewijzigd mandje en ververst de vervaltijd. Een
    bak die uit het mandje verdwijnt komt hiermee niet vanzelf vrij; die vervalt
    binnen tien minuten vanzelf, en dat is precies waarom er een vervaltijd is.

    Er wordt nooit meer vastgehouden dan er in de bak zit: een hold is bedoeld om
    een klant die staat af te rekenen niet te laten inhalen, niet om ruimte te
    claimen die er niet is. Per vasthouder hooguit ``HOLDER_SHARE`` van de pot, en
    met *client_ip* alle vasthouders vanaf dat IP samen hooguit ``IP_SHARE``. Dat is
    een zachte grens: de harde muur blijft ``check_and_reserve`` bij het indienen.
    """
    from products.models import DoughPool
    from products.services.dough_layer import pool_state_for

    claims = []
    for gevraagd in dough_for_cart(tenant, pickup_date, items):
        # Nooit meer vasthouden dan er in de bak zit. Zonder deze grens houdt een
        # mandje van honderd regels maal negenhonderd stuks tienduizenden kilo's
        # vast die niet bestaan, en zakt de teller naar nul voor iedereen. Wat er
        # al vastgehouden is telt niet mee: dat begrenst zichzelf al.
        pool = DoughPool.objects.for_tenant(tenant).filter(pk=gevraagd.pool_id).first()
        staat = pool_state_for(pool, pickup_date, tenant) if pool is not None else None
        if pool is None or staat is None:
            continue
        # En nooit meer dan een kwart van de pot per vasthouder, en de helft per IP.
        pot = _pot_grams(pool, pickup_date)
        grams = min(gevraagd.grams, staat.remaining_grams, pot * HOLDER_SHARE)
        if client_ip:
            grams = min(grams, _ip_room(tenant, pool.pk, pickup_date, client_ip, session_key, pot))
        if grams <= 0:
            continue
        claim = gevraagd._replace(grams=grams)
        hold_dough(tenant, claim.pool_id, claim.pickup_date, session_key, claim.grams)
        if client_ip:
            _ip_record(tenant, pool.pk, pickup_date, client_ip, session_key, claim.grams)
        claims.append(claim)
    return claims


def _pot_grams(pool: Any, pickup_date: datetime.date) -> Decimal:
    """De kilo's (in gram) die deze afhaaldag uit de pot kan krijgen."""
    from products.services.dough_window import window_for

    window = window_for(pool, pickup_date)
    if window is None:
        return Decimal(0)
    return sum((bak.grams for bak in window.bakken if pickup_date in bak.pickup_dates), Decimal(0))


def _ip_key(tenant_id: int, pool_id: int, pickup_date: datetime.date, client_ip: str) -> str:
    return f"{_IP_PREFIX}:{_scope(tenant_id, pool_id, pickup_date)}:{ip_bucket(client_ip)}"


def _ip_holds(
    tenant_id: int, pool_id: int, pickup_date: datetime.date, client_ip: str
) -> dict[str, str]:
    """Levende holds vanaf dit IP: {vasthouder: grammen}; verlopen holds vallen weg."""
    holds: dict[str, str] = dict(
        cache.get(_ip_key(tenant_id, pool_id, pickup_date, client_ip)) or {}
    )
    return {
        holder: grams
        for holder, grams in holds.items()
        if cache.get(_hold_key(tenant_id, pool_id, pickup_date, holder)) is not None
    }


def _ip_room(
    tenant: Tenant,
    pool_id: int,
    pickup_date: datetime.date,
    client_ip: str,
    session_key: str,
    pot: Decimal,
) -> Decimal:
    """Wat dit IP nog mag vasthouden naast de andere vasthouders vanaf hetzelfde IP."""
    andere = _ip_holds(tenant.pk, pool_id, pickup_date, client_ip)
    andere.pop(session_key, None)
    bezet = sum((Decimal(grams) for grams in andere.values()), Decimal(0))
    return pot * IP_SHARE - bezet


def _ip_record(
    tenant: Tenant,
    pool_id: int,
    pickup_date: datetime.date,
    client_ip: str,
    session_key: str,
    grams: Decimal,
) -> None:
    holds = _ip_holds(tenant.pk, pool_id, pickup_date, client_ip)
    holds[session_key] = str(grams)
    cache.set(
        _ip_key(tenant.pk, pool_id, pickup_date, client_ip),
        holds,
        timeout=DOUGH_HOLD_TTL_SECONDS,
    )


def release_cart_dough(
    tenant: Tenant,
    pickup_date: datetime.date,
    session_key: str,
    items: Sequence[tuple[int, int]],
) -> None:
    """Geef het deeg van dit mandje weer vrij (bestelling rond).

    Vanaf dat moment telt de bestelling zelf mee in het verbruik; bleef de hold
    staan, dan ging hetzelfde deeg er twee keer af.
    """
    for claim in dough_for_cart(tenant, pickup_date, items):
        release_dough(tenant, claim.pool_id, claim.pickup_date, session_key)
