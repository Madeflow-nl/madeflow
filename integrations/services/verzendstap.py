"""Waar staat een post-bestelling? (docs/features/verzendkoppeling.md, "Statuslijn").

Waarheids-contract: dit is de enige plek die uit orderstatus, ``Order.ingepakt_op`` en de
heen-zending afleidt in welke stap een post-bestelling staat en welke acties nu kunnen.
De orderlijst, de orderdetail en de status-polling lezen alleen dit; nergens anders wordt
dezelfde afleiding opnieuw gedaan. Puur: geen query, de caller geeft de zending mee.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from integrations.services.zending_label import ADRESDELEN
from integrations.vervoerders.base import AANGEVRAAGD, BEZORGD, FOUT, LABEL_GEMAAKT, ONDERWEG

logger = logging.getLogger(__name__)

STAPPEN = ("Betaald", "Ingepakt", "Label", "Onderweg", "Bezorgd")

# Acties zoals de knoppen ze kennen.
ACTIE_INGEPAKT = "ingepakt"
ACTIE_LABEL = "label_maken"
ACTIE_PRINTEN = "printen"
ACTIE_ADRES = "adres"
ACTIE_VERZONDEN = "verzonden"  # zonder koppeling: de bakker meldt zelf dat hij op de post ging
ACTIE_BEZORGD = "bezorgd"  # zonder koppeling: geen bezorgd-scan, de bakker rondt zelf af

# Stap -> (badgetekst, kleurvariant voor badge--* en ostat--*).
_WEERGAVE: dict[str, tuple[str, str]] = {
    # Besluit 7 okt 2026: Betaald in de merkkleur van de bakkerij, de rest in vaste
    # MadeFlow-kleuren (geel, paars, oranje, rood, groen).
    "betaald": ("Betaald", "accent"),
    "adres": ("Adres incompleet", "oranje"),
    "ingepakt": ("Ingepakt", "warning"),
    "label_bezig": ("Label wordt gemaakt", "paars-licht"),
    "label_klaar": ("Label klaar", "paars"),
    "label_fout": ("Label mislukt", "oranje"),
    "onderweg": ("Onderweg", "success-light"),
    "bezorgd": ("Bezorgd", "success"),
}
_ORDERSTATUSSEN = ("processing", "ready_shipping", "completed")
_BEKEND = ("", AANGEVRAAGD, LABEL_GEMAAKT, ONDERWEG, BEZORGD, FOUT)


@dataclass(frozen=True)
class VerzendStap:
    """Eén post-bestelling zoals de bakker hem leest."""

    stap: str
    tekst: str
    kleur: str
    stappen: tuple[tuple[str, str], ...]  # (naam, "klaar" | "bezig" | "volgende" | "")
    acties: tuple[str, ...]
    fout: str
    track_url: str
    adres_compleet: bool


@dataclass(frozen=True)
class BakkerijStand:
    """Wat per bakkerij bepaalt welke acties er zijn; één keer per verzoek uitgerekend."""

    gekoppeld: bool = True
    ingepakt_mail: bool = True


def bakkerij_stand(tenant: Any) -> BakkerijStand:
    """Is er een actieve vervoerder-koppeling en staat de ingepakt-mail aan? (2 queries)"""
    from integrations.services.vervoerder_koppeling import actieve_koppeling
    from notifications.models import Verzendmails

    instelling = Verzendmails.objects.for_tenant(tenant).first()
    return BakkerijStand(
        gekoppeld=actieve_koppeling(tenant) is not None,
        ingepakt_mail=instelling is None or instelling.ingepakt_aan,
    )


def adres_compleet(order: Any) -> bool:
    """Heeft de order alle adresdelen die het label nodig heeft?"""
    return all(getattr(order, veld) for veld in ADRESDELEN)


def verzendstap(
    order: Any, zending: Any | None, stand: BakkerijStand | None = None
) -> VerzendStap | None:
    """De stap van een post-bestelling, of ``None`` als het geen (betaalde) post-bestelling is.

    ``zending`` is de heen-zending of ``None``. Zonder koppeling (``stand``) maakt de bakker het
    label zelf en meldt hij "Verzonden"; dan telt het adres niet mee. Een zending die al
    onderweg is volgt gewoon de zending.
    Fail-closed: een onbekende zendingstatus geeft Betaald zonder acties (en een log), nooit
    een verzonnen stap.
    """
    # audit: geen gebruikersactie - pure afleiding voor de weergave
    if not order.shipping_method or order.status not in _ORDERSTATUSSEN:
        return None
    status = zending.status if zending is not None else ""
    if status not in _BEKEND:
        logger.warning("verzendstap_onbekende_zendingstatus", extra={"status": status})
        return _bouw(order, zending, "betaald", ())
    # Zonder (actieve) koppeling komt er geen scan meer: ook een achtergebleven zending van een
    # eerdere koppeling die nog niet onderweg is, gaat via zelf "Verzonden" melden.
    zelf = (
        stand is not None
        and not stand.gekoppeld
        and status in ("", FOUT, AANGEVRAAGD, LABEL_GEMAAKT)
    )
    stap, acties = _stap_en_acties(order, status, zelf=zelf)
    acties = _herstel_acties(zending, stap, acties)
    return _bouw(order, zending, stap, acties)


def _herstel_acties(zending: Any, stap: str, acties: tuple[str, ...]) -> tuple[str, ...]:
    """Geen dood spoor: een hangende aanvraag of een label zonder PDF kan opnieuw."""
    from integrations.services.zending_label import label_ontbreekt, zending_hangt

    if stap == "label_bezig" and zending_hangt(zending):
        return (ACTIE_LABEL,)
    if stap == "label_klaar" and label_ontbreekt(zending):
        return (ACTIE_LABEL, *(a for a in acties if a != ACTIE_PRINTEN))
    return acties


def _stap_en_acties(order: Any, status: str, *, zelf: bool) -> tuple[str, tuple[str, ...]]:
    if order.status == "completed" or status == BEZORGD:
        return "bezorgd", ()
    if order.status == "ready_shipping" or status == ONDERWEG:
        # Zonder koppeling komt er geen bezorgd-scan: de bakker meldt het zelf.
        return "onderweg", (ACTIE_BEZORGD,) if zelf else ()
    if zelf:
        if order.ingepakt_op:
            return "ingepakt", (ACTIE_VERZONDEN, ACTIE_PRINTEN)
        return "betaald", (ACTIE_INGEPAKT, ACTIE_PRINTEN)
    inpakken = () if order.ingepakt_op else (ACTIE_INGEPAKT,)
    if status == AANGEVRAAGD:
        return "label_bezig", ()
    if status == LABEL_GEMAAKT:
        return "label_klaar", (ACTIE_PRINTEN, *inpakken)
    if not adres_compleet(order):
        return "adres", (ACTIE_ADRES, *inpakken)
    if status == FOUT:
        return "label_fout", (ACTIE_ADRES, ACTIE_LABEL)
    if order.ingepakt_op:
        return "ingepakt", (ACTIE_LABEL,)
    return "betaald", (ACTIE_INGEPAKT, ACTIE_LABEL)


def _bouw(order: Any, zending: Any | None, stap: str, acties: tuple[str, ...]) -> VerzendStap:
    tekst, kleur = _WEERGAVE[stap]
    if stap == "betaald" and _op_rekening(order):
        tekst = "Op rekening"
    status = zending.status if zending is not None else ""
    return VerzendStap(
        stap=stap,
        tekst=tekst,
        kleur=kleur,
        stappen=_vijf_stappen(order, status),
        acties=acties,
        fout=zending.fout_melding if zending is not None and status == FOUT else "",
        track_url=(zending.track_url if zending is not None else "") or order.track_trace_url or "",
        adres_compleet=adres_compleet(order),
    )


def _op_rekening(order: Any) -> bool:
    """Op rekening is nog niet betaald: dan geen "Betaald" tonen."""
    return getattr(order, "payment_method", "") == "on_account"


def _vijf_stappen(order: Any, status: str) -> tuple[tuple[str, str], ...]:
    bezorgd = order.status == "completed" or status == BEZORGD
    onderweg = bezorgd or order.status == "ready_shipping" or status == ONDERWEG
    label = onderweg or status == LABEL_GEMAAKT
    klaar = (True, bool(order.ingepakt_op) or onderweg, label, onderweg, bezorgd)
    staten: list[str] = []
    # Een stap die bezig is, is de huidige: dan licht er geen "volgende" op.
    volgende_gezet = status == AANGEVRAAGD
    for index, is_klaar in enumerate(klaar):
        if is_klaar:
            staten.append("klaar")
        elif index == 2 and status == AANGEVRAAGD:
            staten.append("bezig")
        elif not volgende_gezet:
            staten.append("volgende")
            volgende_gezet = True
        else:
            staten.append("")
    namen = ("Op rekening", *STAPPEN[1:]) if _op_rekening(order) else STAPPEN
    return tuple(zip(namen, staten, strict=True))


def heen_zending_prefetch(tenant: Any) -> Any:
    """Prefetch van de heen-zending (``order.heen_zendingen``): één query voor de hele lijst."""
    from django.db.models import Prefetch

    from integrations.models import Zending

    return Prefetch(
        "zendingen",
        queryset=Zending.objects.filter(tenant=tenant, richting="heen"),
        to_attr="heen_zendingen",
    )


def verzendstap_payload(order: Any, stand: BakkerijStand | None = None) -> dict[str, Any] | None:
    """De verzendstap als JSON voor de orderlijst; leest ``order.heen_zendingen`` (prefetch).

    ``ingepakt_mail``: krijgt de klant echt een mail bij Ingepakt (mail aan en een adres)?
    De bevestiging in de lijst zegt het alleen als het waar is.
    """
    # audit: geen gebruikersactie - weergave
    stand = stand or BakkerijStand()
    zendingen = getattr(order, "heen_zendingen", None) or []
    stap = verzendstap(order, zendingen[0] if zendingen else None, stand)
    if stap is None:
        return None
    klant = order.customer if order.customer_id else None
    herroepen = _herroeping_open(order)
    return {
        "herroepen": herroepen,
        "gekoppeld": stand.gekoppeld,
        "ingepakt_mail": stand.ingepakt_mail and bool(klant and klant.email),
        "klant_email": bool(klant and klant.email),
        "stap": stap.stap,
        "tekst": stap.tekst,
        "kleur": stap.kleur,
        "stappen": [{"naam": naam, "staat": staat} for naam, staat in stap.stappen],
        "acties": list(stap.acties),
        "fout": stap.fout,
        "track_url": stap.track_url,
        "adres_compleet": stap.adres_compleet,
        "soort": "Brievenbuspakje" if order.shipping_method == "brievenbuspakje" else "Pakket",
        "adres": {
            "regel": order.shipping_address_1 or "",
            "straat": order.shipping_street or "",
            "huisnummer": order.shipping_house_number or "",
            "toevoeging": order.shipping_house_number_suffix or "",
            "postcode": order.shipping_postcode or "",
            "plaats": order.shipping_city or "",
        },
        **(_herroepen_weergave(order, stap) if herroepen else {}),
    }


def _herroeping_open(order: Any) -> bool:
    if order.status != "processing":
        return False
    from orders.services.herroeping import open_herroeping_voor_verzending

    return open_herroeping_voor_verzending(order)


def _herroepen_weergave(order: Any, stap: VerzendStap) -> dict[str, Any]:
    """Open herroeping vóór verzending: rode chip, geen label- of verzonden-knop (COMMIT_08)."""
    from orders.services.herroeping import HERROEPING_OPEN_ZIN

    geblokkeerd = (ACTIE_LABEL, ACTIE_VERZONDEN, ACTIE_INGEPAKT, ACTIE_PRINTEN)
    return {
        "tekst": "Herroepen",
        "kleur": "danger",
        "acties": [a for a in stap.acties if a not in geblokkeerd],
        "fout": HERROEPING_OPEN_ZIN.format(nummer=order.order_number or order.pk),
    }


# Bezorgd blijft twee weken in het filter staan; daarna is het geschiedenis.
BEZORGD_ZICHTBAAR_DAGEN = 14


def post_te_doen_q() -> Any:
    """Post-bestellingen die nog verzonden moeten worden: de teller op de tab Post.

    Eén bron voor de tab-teller (``sidebar_service``) en de stap ``te_doen`` hieronder.
    Split-parents nooit (hun kinderen gaan op pad).
    """
    from django.db.models import Q

    return Q(status="processing", is_split_parent=False) & ~Q(shipping_method="")


def verstuurt_per_post(tenant: Any) -> bool:
    """Heeft deze bakkerij ooit per post verstuurd? Zo niet, dan geen tab Post en geen schakelaar.

    Eén ``exists``-query; de tabbalk vraagt het alleen op de bestellingenpagina's.
    """
    # audit: geen gebruikersactie - weergave
    from orders.models import Order

    return bool(Order.objects.for_tenant(tenant).exclude(shipping_method="").exists())


def per_post_orders(orders_qs: Any, stap: str) -> tuple[Any, dict[str, int]]:
    """Post-orders in de gekozen stap (``te_doen``, ``onderweg``, ``bezorgd``; leeg = alle drie)
    plus tellers. Split-parents nooit (hun kinderen gaan op pad). Eén aggregate-query.

    Volgorde: eerst wat nog weg moet, dan onderweg, dan bezorgd; binnen een stap op dag.
    """
    # audit: geen gebruikersactie - query voor de orderlijst
    from datetime import timedelta

    from django.db.models import Case, Count, IntegerField, Q, Value, When
    from django.utils import timezone

    grens = timezone.localdate() - timedelta(days=BEZORGD_ZICHTBAAR_DAGEN)
    filters = {
        "te_doen": post_te_doen_q(),
        "onderweg": Q(status="ready_shipping"),
        "bezorgd": Q(status="completed", delivery_date__gte=grens),
    }
    basis = orders_qs.exclude(shipping_method="").exclude(is_split_parent=True)
    tellers = basis.aggregate(**{naam: Count("id", filter=f) for naam, f in filters.items()})
    gekozen = filters.get(stap, filters["te_doen"] | filters["onderweg"] | filters["bezorgd"])
    volgorde = Case(
        When(status="processing", then=Value(0)),
        When(status="ready_shipping", then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    return (
        basis.filter(gekozen)
        .annotate(_post_volgorde=volgorde)
        .order_by("_post_volgorde", "delivery_date", "pk"),
        tellers,
    )


def verzend_payloads(orders: Any, tenant: Any) -> dict[int, dict[str, Any] | None]:
    """Per post-order de payload voor de lijst; koppeling en mail-instelling alleen als er
    post-orders zijn (dan +2 queries, anders geen)."""
    # audit: geen gebruikersactie - weergave
    post = [order for order in orders if order.shipping_method]
    if not post:
        return {}
    stand = bakkerij_stand(tenant)
    return {order.pk: verzendstap_payload(order, stand) for order in post}
