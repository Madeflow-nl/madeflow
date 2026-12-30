"""Klant-tijdlijn: wat er met één klant gebeurde, in één lijst met gewone zinnen.

Leeskant van ``docs/plans/PLAN_KLANT_TIJDLIJN.md``. Voegt vijf bronnen samen tot rijen,
nieuwste boven, per dag gegroepeerd:

- ``Order`` (geplaatst/aangemaakt) en ``OrderStatusLog`` (geannuleerd);
- ``EmailDeliveryLog`` (bezorgd of mislukt; "verstuurd" bestaat daar niet);
- ``ActivityLog`` op de klant (``target_type="customer"``) en op zijn webshop-account
  (inloglink, account aangemaakt, mislukte bestelpoging);
- ``ProductRating`` (de sterren die de klant gaf, met de reactietekst erbij).

Elke bron krijgt de tenant mee; een klant van een andere tenant levert een lege lijst.
Paginering: elke bron levert hooguit ``pagina * 50 + 1`` rijen, de samengevoegde lijst
wordt daarna gesneden. Zo klopt de volgorde over bronnen heen zonder alles te laden.
Maximaal zes queries per pagina. Geen IP-adres of user-agent (die staan er niet in).
Zinnen zijn hele zinnen met placeholders (ADR-0010).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Case, F, Q, When
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext_noop, ngettext, pgettext
from django.utils.translation import gettext as _

from accounts.models import CustomerAccount
from core.constants import (
    BEOORDELING_KLACHT_TOT_STERREN,
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_FAILED,
)
from core.models import ActivityLog
from core.templatetags.core_tags import bedrag_heel
from notifications.models import EmailDeliveryLog
from notifications.services.email_type_labels import label_for
from notifications.services.mail_history import FAILED_EVENT_TYPES
from orders.models import Order, OrderStatusLog
from products.models import Product, ProductRating

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer

PAGINA_GROOTTE = 50

SOORT_BESTELLINGEN = "bestellingen"
SOORT_MAILS = "mails"
SOORT_INLOGGEN = "inloggen"
SOORT_OVERIG = "overig"
SOORTEN: dict[str, str] = {
    SOORT_BESTELLINGEN: gettext_noop("Bestellingen"),
    SOORT_MAILS: gettext_noop("Mails"),
    SOORT_INLOGGEN: gettext_noop("Inloggen"),
    SOORT_OVERIG: gettext_noop("Klantgegevens"),
}

# Fijnere aanduiding binnen een soort, alleen voor de template (eigen icoon). Geen
# filtersleutel: een beoordeling valt onder de soort "Bestellingen".
SUBSOORT_BEOORDELING = "beoordeling"

ACTIE_POGING = "bestelpoging_geweigerd"
INLOG_ACTIES = ("webshop_ingelogd_via_link", "magic_link_aangevraagd")
ACCOUNT_TARGETS = ("customeraccount", "customer_account")

# De constanten hieronder zijn de Nederlandse bron (``gettext_noop``); ze worden vertaald
# op het moment dat de rij wordt opgebouwd, in de taal van het verzoek. Plaatshouders
# zijn benoemd (``%(naam)s``); de gegevens zelf (klantnamen, productnamen, bedragen,
# meldingen die ooit in de database zijn bewaard) blijven zoals ze zijn.
ACTIE_ZINNEN: dict[str, str] = {
    "webshop_ingelogd_via_link": gettext_noop(
        "Binnengekomen in de webshop via de link in een mail"
    ),
    "magic_link_aangevraagd": gettext_noop("Inloglink voor de webshop aangevraagd"),
    "consumer_account_created": gettext_noop("Webshop-account aangemaakt"),
    "customer_account_created": gettext_noop("Webshop-account aangemaakt"),
    "customer_account_activated": gettext_noop("Webshop-account geactiveerd"),
    "customer_account_deactivated": gettext_noop("Webshop-account gedeactiveerd"),
    "customer_created": gettext_noop("Klant aangemaakt"),
    "customer_edited": gettext_noop("Klantgegevens gewijzigd"),
    "customer_category_changed": gettext_noop("Klantgroep gewijzigd"),
    "customer_email_reactivated": gettext_noop("E-mailadres weer actief gezet"),
    "customer_facturatie_mode_updated": gettext_noop("Facturatie-instelling gewijzigd"),
    "customer_deleted": gettext_noop("Klant verwijderd"),
    "customer_archived": gettext_noop("Klant gearchiveerd"),
    "customer_unarchived": gettext_noop("Klant uit het archief gehaald"),
    "customer_merged": gettext_noop("Samengevoegd met een dubbele klant"),
    "bestelherinnering_ingesteld": gettext_noop("Bestelherinnering ingesteld in de webshop"),
}
# Neutraal: een onbekende actie kan van de klant zelf of van de backoffice komen.
ONBEKENDE_ACTIE_ZIN = gettext_noop("Wijziging bij deze klant")

POGING_ZINNEN: dict[str, str] = {
    "botcontrole": gettext_noop("Bestelling geweigerd: de beveiligingscontrole lukte niet."),
    "capaciteit": gettext_noop("Bestelling geweigerd: er was niet genoeg ruimte meer op die dag."),
    "tijdslot_vol": gettext_noop("Bestelling geweigerd: het gekozen tijdsblok was vol."),
    "dag_niet_mogelijk": gettext_noop("Bestelling geweigerd: die dag kon niet meer."),
    "validatie": gettext_noop("Bestelling geweigerd: de gegevens klopten niet."),
    "overig": gettext_noop("Bestelling geweigerd."),
}
POGING_MET_MELDING = gettext_noop('Bestelling geweigerd met de melding "%(melding)s".')
# Enkelvoud en meervoud staan samen in ``ngettext`` bij het gebruik (``mandje_zin``).
BEDRAG_INCL = gettext_noop("Samen ca. %(bedrag)s.")
BEDRAG_EXCL = gettext_noop("Samen ca. %(bedrag)s excl. btw.")
PRODUCT_REGEL = "{aantal}x {naam}"
ONBEKEND_PRODUCT = gettext_noop("Product dat niet meer bestaat")

# Beoordelingen: elke score is een rij; de grens voor "ging mis" is dezelfde als op de
# dankpagina en in de dagmail (core.constants.BEOORDELING_KLACHT_TOT_STERREN).
BEOORDELING_MISGING_TOT = BEOORDELING_KLACHT_TOT_STERREN
BEOORDELING_ZIN = gettext_noop("%(product)s beoordeeld met %(sterren)s van de 5 sterren.")

MAIL_ZINNEN: dict[str, str] = {
    EmailDeliveryLog.EventType.DELIVERED: gettext_noop("%(mail)s bezorgd"),
    EmailDeliveryLog.EventType.PERMANENT_FAIL: gettext_noop(
        "%(mail)s kwam niet aan: het adres weigerde de mail"
    ),
    EmailDeliveryLog.EventType.TEMPORARY_FAIL: gettext_noop(
        "%(mail)s kon tijdelijk niet worden afgeleverd"
    ),
    EmailDeliveryLog.EventType.COMPLAINED: gettext_noop(
        "%(mail)s is door de klant als spam gemarkeerd"
    ),
}

ORDER_ZINNEN: dict[str, str] = {
    "webshop": gettext_noop(
        "Bestelling %(nummer)s geplaatst in de webshop, %(wijze)s %(datum)s, %(bedrag)s"
    ),
    "staff_backoffice": gettext_noop(
        "Bestelling %(nummer)s aangemaakt in de backoffice, %(wijze)s %(datum)s, %(bedrag)s"
    ),
    "recurring_cron": gettext_noop(
        "Bestelling %(nummer)s aangemaakt uit de vaste bestelling, %(wijze)s %(datum)s, %(bedrag)s"
    ),
    "kassa": gettext_noop(
        "Bestelling %(nummer)s aangemaakt aan de kassa, %(wijze)s %(datum)s, %(bedrag)s"
    ),
    "": gettext_noop("Bestelling %(nummer)s aangemaakt, %(wijze)s %(datum)s, %(bedrag)s"),
}
ORDER_ZINNEN_ZONDER_DATUM: dict[str, str] = {
    "webshop": gettext_noop("Bestelling %(nummer)s geplaatst in de webshop, %(bedrag)s"),
    "staff_backoffice": gettext_noop(
        "Bestelling %(nummer)s aangemaakt in de backoffice, %(bedrag)s"
    ),
    "recurring_cron": gettext_noop(
        "Bestelling %(nummer)s aangemaakt uit de vaste bestelling, %(bedrag)s"
    ),
    "kassa": gettext_noop("Bestelling %(nummer)s aangemaakt aan de kassa, %(bedrag)s"),
    "": gettext_noop("Bestelling %(nummer)s aangemaakt, %(bedrag)s"),
}
STATUS_ZINNEN: dict[str, str] = {
    ORDER_STATUS_CANCELLED: gettext_noop("Bestelling %(nummer)s geannuleerd"),
    ORDER_STATUS_FAILED: gettext_noop(
        "Betaling van bestelling %(nummer)s mislukt; de bestelling staat niet"
    ),
}
WIJZE = {
    "pickup": gettext_noop("afhalen"),
    "delivery": gettext_noop("bezorgen"),
}

# Korte koppen voor de ingeklapte regel: het soort gebeurtenis eerst, zodat ook op een
# telefoon zonder openklikken te zien is wat het is. De hele zin staat eronder.
KOP_BESTELD = gettext_noop("Besteld: %(nummer)s")
STATUS_KOPPEN: dict[str, str] = {
    ORDER_STATUS_CANCELLED: gettext_noop("Geannuleerd: %(nummer)s"),
    ORDER_STATUS_FAILED: gettext_noop("Betaling mislukt: %(nummer)s"),
}
MAIL_KOPPEN: dict[str, str] = {
    EmailDeliveryLog.EventType.DELIVERED: gettext_noop("%(mail)s bezorgd"),
    EmailDeliveryLog.EventType.PERMANENT_FAIL: gettext_noop("%(mail)s niet aangekomen"),
    EmailDeliveryLog.EventType.TEMPORARY_FAIL: gettext_noop("%(mail)s vertraagd"),
    EmailDeliveryLog.EventType.COMPLAINED: gettext_noop("%(mail)s als spam gemeld"),
}
ACTIE_KOPPEN: dict[str, str] = {
    "webshop_ingelogd_via_link": gettext_noop("Binnen via link in mail"),
    "magic_link_aangevraagd": gettext_noop("Inloglink aangevraagd"),
}
KOP_POGING = gettext_noop("Bestelling geweigerd")
LINK_BESTELLING = gettext_noop("Bekijk bestelling")


@dataclass(frozen=True)
class TijdlijnRij:
    """Eén gebeurtenis: tijd, soort, korte kop, hele zin en optioneel link of producten.

    ``subsoort`` is een fijnere aanduiding binnen de soort (nu alleen
    ``SUBSOORT_BEOORDELING``), zodat de template een eigen icoon kan kiezen zonder dat
    er een filtersoort bij komt. ``bron_id`` is de pk van het bronrecord en wordt alleen
    gevuld waar de rij een eigen actie heeft (nu: de beoordeling die weg kan).
    """

    tijd: datetime.datetime
    soort: str
    zin: str
    subsoort: str = ""
    bron_id: int = 0
    kop: str = ""
    misging: bool = False
    detail: str = ""
    link: str = ""
    link_label: str = ""
    producten: tuple[str, ...] = ()
    regels: tuple[tuple[int, int], ...] = field(default=(), repr=False)

    @property
    def titel(self) -> str:
        """Wat de ingeklapte regel toont: de kop, of de zin als die al kort is."""
        return self.kop or self.zin

    @property
    def heeft_inhoud(self) -> bool:
        """Is er bij openklappen meer te zien dan de titel?"""
        return bool(self.titel != self.zin or self.detail or self.producten or self.link)


@dataclass(frozen=True)
class TijdlijnDag:
    """Een dagkop ("Vandaag", "Gisteren", "ma 5 okt") met de rijen van die dag."""

    label: str
    rijen: list[TijdlijnRij]


@dataclass(frozen=True)
class Tijdlijn:
    """Eén pagina van de tijdlijn."""

    dagen: list[TijdlijnDag]
    pagina: int
    heeft_volgende: bool


def bouw_tijdlijn(
    customer: Customer,
    tenant: Tenant,
    *,
    soort: str | None = None,
    alleen_misging: bool = False,
    pagina: int = 1,
) -> Tijdlijn:
    """Bouw één pagina (50 rijen) van de tijdlijn van ``customer`` binnen ``tenant``.

    Contract: fail-closed op tenant (klant van een andere tenant -> lege tijdlijn, geen
    query). ``soort`` is een sleutel uit ``SOORTEN`` of ``None`` voor alles;
    ``alleen_misging`` houdt geweigerde pogingen, mislukte betalingen, mislukte mails en
    beoordelingen van drie sterren of lager over.
    ``pagina`` begint bij 1. Tijden in lokale tijd. Hooguit zes queries.
    """
    pagina = max(pagina, 1)
    if customer.tenant_id != tenant.pk:
        return Tijdlijn(dagen=[], pagina=pagina, heeft_volgende=False)
    limiet = pagina * PAGINA_GROOTTE + 1
    rijen: list[TijdlijnRij] = []
    if soort in (None, SOORT_BESTELLINGEN):
        rijen += _order_rijen(customer, tenant, limiet, alleen_misging)
        rijen += _beoordeling_rijen(customer, tenant, limiet, alleen_misging)
    if soort in (None, SOORT_MAILS):
        rijen += _mail_rijen(customer, tenant, limiet, alleen_misging)
    if soort != SOORT_MAILS:
        rijen += _activiteit_rijen(customer, tenant, limiet, soort, alleen_misging)
    rijen.sort(key=lambda rij: rij.tijd, reverse=True)
    start = (pagina - 1) * PAGINA_GROOTTE
    deel = _met_productnamen(rijen[start : start + PAGINA_GROOTTE], tenant)
    return Tijdlijn(
        dagen=_groepeer_per_dag(deel),
        pagina=pagina,
        heeft_volgende=len(rijen) > start + PAGINA_GROOTTE,
    )


def _order_rijen(
    customer: Customer, tenant: Tenant, limiet: int, alleen_misging: bool
) -> list[TijdlijnRij]:
    """Bestellingen van deze klant plus annuleringen en mislukte betalingen (twee queries).

    Bij ``alleen_misging`` alleen de mislukte betalingen: een annulering is een keuze,
    geen fout.
    """
    statussen = (ORDER_STATUS_FAILED,) if alleen_misging else tuple(STATUS_ZINNEN)
    rijen = [] if alleen_misging else _geplaatst_rijen(customer, tenant, limiet)
    logs = (
        OrderStatusLog.objects.filter(
            order__tenant=tenant, order__customer=customer, new_status__in=statussen
        )
        .select_related("order")
        .order_by("-created_at", "-id")[:limiet]
    )
    for log in logs:
        rijen.append(
            TijdlijnRij(
                tijd=log.created_at,
                soort=SOORT_BESTELLINGEN,
                zin=_(STATUS_ZINNEN[log.new_status])
                % {"nummer": log.order.order_number or log.order_id},
                kop=_(STATUS_KOPPEN[log.new_status])
                % {"nummer": log.order.order_number or log.order_id},
                misging=log.new_status == ORDER_STATUS_FAILED,
                link=reverse("orders:detail", args=[log.order_id]),
                link_label=_(LINK_BESTELLING),
            )
        )
    return rijen


def _geplaatst_rijen(customer: Customer, tenant: Tenant, limiet: int) -> list[TijdlijnRij]:
    """Bestellingen op hun besteldatum (``order_date``; bij geïmporteerde orders is
    ``created_at`` de importdag), een deelorder na splitsen op het splitmoment
    (``order_date`` is daar die van de oorspronkelijke order)."""
    orders = list(
        Order.objects.for_tenant(tenant)
        .filter(customer=customer)
        .annotate(
            tijdstip=Case(
                When(split_parent__isnull=False, then=F("created_at")),
                default=F("order_date"),
            )
        )
        .order_by("-tijdstip", "-id")
        .only(
            "id", "order_number", "order_date", "created_at", "created_via", "total",
            "fulfilment_type", "pickup_date", "delivery_date", "split_parent_id",
        )[:limiet]
    )  # fmt: skip
    return [_order_rij(order) for order in orders]


def _order_rij(order: Order) -> TijdlijnRij:
    nummer = order.order_number or str(order.pk)
    datum = order.delivery_date or order.pickup_date
    wijze = _wijze(order.fulfilment_type)
    if datum and wijze:
        sjabloon = ORDER_ZINNEN.get(order.created_via, ORDER_ZINNEN[""])
        zin = _(sjabloon) % {
            "nummer": nummer,
            "wijze": wijze,
            "datum": korte_datum(datum),
            "bedrag": _euro(order.total),
        }
    else:
        sjabloon = ORDER_ZINNEN_ZONDER_DATUM.get(order.created_via, ORDER_ZINNEN_ZONDER_DATUM[""])
        zin = _(sjabloon) % {"nummer": nummer, "bedrag": _euro(order.total)}
    return TijdlijnRij(
        tijd=order.tijdstip,  # type: ignore[attr-defined]  # annotatie uit _geplaatst_rijen
        soort=SOORT_BESTELLINGEN,
        zin=zin,
        kop=_(KOP_BESTELD) % {"nummer": nummer},
        link=reverse("orders:detail", args=[order.pk]),
        link_label=_(LINK_BESTELLING),
    )


def _beoordeling_rijen(
    customer: Customer, tenant: Tenant, limiet: int, alleen_misging: bool
) -> list[TijdlijnRij]:
    """Sterren die deze klant gaf, elke score van 1 tot en met 5 (één query).

    ``ProductRating`` heeft geen tenant-veld, dus de scoping loopt via ``order__tenant``;
    dat is hier de enige bewaker. Bij ``alleen_misging`` blijven de beoordelingen van
    ``BEOORDELING_MISGING_TOT`` sterren of lager over. De reactietekst is het detail.
    """
    qs = ProductRating.objects.filter(customer=customer, order__tenant=tenant)
    if alleen_misging:
        qs = qs.filter(stars__lte=BEOORDELING_MISGING_TOT)
    rijen = []
    for rating in qs.select_related("product").order_by("-created_at", "-id")[:limiet]:
        velden = {"product": rating.product.name or _(ONBEKEND_PRODUCT), "sterren": rating.stars}
        rijen.append(
            TijdlijnRij(
                tijd=rating.created_at,
                soort=SOORT_BESTELLINGEN,
                subsoort=SUBSOORT_BEOORDELING,
                bron_id=rating.pk,
                zin=_(BEOORDELING_ZIN) % velden,
                kop=ngettext(
                    "Beoordeling: %(sterren)s ster, %(product)s",
                    "Beoordeling: %(sterren)s sterren, %(product)s",
                    rating.stars,
                )
                % velden,
                misging=rating.stars <= BEOORDELING_MISGING_TOT,
                detail=rating.feedback,
                link=reverse("orders:detail", args=[rating.order_id]),
                link_label=_(LINK_BESTELLING),
            )
        )
    return rijen


def _mail_rijen(
    customer: Customer, tenant: Tenant, limiet: int, alleen_misging: bool
) -> list[TijdlijnRij]:
    """Bezorgde en mislukte mails naar het e-mailadres van de klant, binnen de tenant."""
    if not customer.email:
        return []
    qs = EmailDeliveryLog.objects.filter(tenant=tenant, recipient_email__iexact=customer.email)
    if alleen_misging:
        qs = qs.filter(event_type__in=FAILED_EVENT_TYPES)
    rijen = []
    for mail in qs.order_by("-created_at", "-id")[:limiet]:
        sjabloon = MAIL_ZINNEN.get(mail.event_type, MAIL_ZINNEN["delivered"])
        rijen.append(
            TijdlijnRij(
                tijd=mail.created_at,
                soort=SOORT_MAILS,
                zin=_(sjabloon) % {"mail": label_for(mail.email_type)},
                kop=_(MAIL_KOPPEN.get(mail.event_type, MAIL_KOPPEN["delivered"]))
                % {"mail": label_for(mail.email_type)},
                misging=mail.event_type in FAILED_EVENT_TYPES,
                link=reverse("orders:detail", args=[mail.order_id]) if mail.order_id else "",
                link_label=_(LINK_BESTELLING) if mail.order_id else "",
            )
        )
    return rijen


def _activiteit_rijen(
    customer: Customer, tenant: Tenant, limiet: int, soort: str | None, alleen_misging: bool
) -> list[TijdlijnRij]:
    """Activiteiten op de klant en op zijn webshop-account (één query, account als subquery)."""
    if alleen_misging and soort not in (None, SOORT_BESTELLINGEN):
        return []  # alleen een bestelpoging kan als activiteit misgaan
    account_ids = CustomerAccount.objects.filter(customer=customer, tenant=tenant).values("pk")
    qs = ActivityLog.objects.for_tenant(tenant).filter(
        Q(target_type="customer", target_id=customer.pk)
        | Q(target_type__in=ACCOUNT_TARGETS, target_id__in=account_ids)
    )
    if alleen_misging or soort == SOORT_BESTELLINGEN:
        qs = qs.filter(action=ACTIE_POGING)
    elif soort == SOORT_INLOGGEN:
        qs = qs.filter(action__in=INLOG_ACTIES)
    elif soort == SOORT_OVERIG:
        qs = qs.exclude(action__in=(ACTIE_POGING, *INLOG_ACTIES))
    return [_activiteit_rij(log) for log in qs.order_by("-created_at", "-id")[:limiet]]


def _activiteit_rij(log: ActivityLog) -> TijdlijnRij:
    if log.action == ACTIE_POGING:
        return _poging_rij(log)
    return TijdlijnRij(
        tijd=log.created_at,
        soort=SOORT_INLOGGEN if log.action in INLOG_ACTIES else SOORT_OVERIG,
        zin=_(ACTIE_ZINNEN.get(log.action, ONBEKENDE_ACTIE_ZIN)),
        kop=_(ACTIE_KOPPEN[log.action]) if log.action in ACTIE_KOPPEN else "",
    )


def _poging_rij(log: ActivityLog) -> TijdlijnRij:
    """Een geweigerde bestelpoging: reden in gewone taal plus wat er in het mandje zat."""
    changes: dict[str, Any] = log.changes or {}
    reden = changes.get("reden", "overig")
    melding = changes.get("melding") or ""
    if reden in ("validatie", "capaciteit") and melding:
        # De melding is de zin die de klant destijds zag en blijft zoals bewaard.
        zin = _(POGING_MET_MELDING) % {"melding": melding.rstrip(".")}
    else:
        zin = _(POGING_ZINNEN.get(reden, POGING_ZINNEN["overig"]))
    regels = tuple(
        (int(regel["product_id"]), int(regel["aantal"])) for regel in changes.get("regels", [])
    )
    return TijdlijnRij(
        tijd=log.created_at,
        soort=SOORT_BESTELLINGEN,
        zin=zin,
        kop=_(KOP_POGING),
        misging=True,
        detail=mandje_zin(regels, changes) if regels else "",
        regels=regels,
    )


def mandje_zin(regels: tuple[tuple[int, int], ...], changes: dict[str, Any]) -> str:
    """ "In het mandje: 13 producten, bezorgen do 8 okt." (ook bruikbaar voor lijst B)."""
    # aantal_producten telt ook regels die buiten de bewaarde (begrensde) lijst vielen.
    aantal = changes.get("aantal_producten") or sum(aantal for _, aantal in regels)
    wijze = _wijze(changes.get("fulfilment", ""))
    datum_iso = changes.get("datum")
    if not (wijze and datum_iso):
        zin = ngettext(
            "In het mandje: %(aantal)s product.",
            "In het mandje: %(aantal)s producten.",
            aantal,
        ) % {"aantal": aantal}
    else:
        datum = korte_datum(datetime.date.fromisoformat(datum_iso))
        zin = ngettext(
            "In het mandje: %(aantal)s product, %(wijze)s %(datum)s.",
            "In het mandje: %(aantal)s producten, %(wijze)s %(datum)s.",
            aantal,
        ) % {"aantal": aantal, "wijze": wijze, "datum": datum}
    return f"{zin} {bedrag}" if (bedrag := bedrag_zin(changes)) else zin


def bedrag_zin(changes: dict[str, Any]) -> str:
    """ "Samen ca. € 377,75." uit een vastgelegde poging; leeg als er geen bedrag is."""
    bedrag = changes.get("bedrag")
    if not bedrag:
        return ""
    sjabloon = BEDRAG_INCL if changes.get("bedrag_incl_btw", True) else BEDRAG_EXCL
    return _(sjabloon) % {"bedrag": _euro(Decimal(bedrag))}


def _met_productnamen(rijen: list[TijdlijnRij], tenant: Tenant) -> list[TijdlijnRij]:
    """Vul productnamen in voor de pogingen op deze pagina (één query, alleen indien nodig)."""
    ids = {product_id for rij in rijen for product_id, _ in rij.regels}
    if not ids:
        return rijen
    namen = dict(Product.objects.for_tenant(tenant).filter(pk__in=ids).values_list("pk", "name"))
    return [
        (
            replace(
                rij,
                producten=tuple(
                    PRODUCT_REGEL.format(aantal=aantal, naam=namen.get(pid, _(ONBEKEND_PRODUCT)))
                    for pid, aantal in rij.regels
                ),
            )
            if rij.regels
            else rij
        )
        for rij in rijen
    ]


def _groepeer_per_dag(rijen: list[TijdlijnRij]) -> list[TijdlijnDag]:
    vandaag = timezone.localdate()
    dagen: list[TijdlijnDag] = []
    for rij in rijen:
        dag = timezone.localtime(rij.tijd).date()
        if not dagen or dagen[-1].label != _dag_label(dag, vandaag):
            dagen.append(TijdlijnDag(label=_dag_label(dag, vandaag), rijen=[]))
        dagen[-1].rijen.append(rij)
    return dagen


def _dag_label(dag: datetime.date, vandaag: datetime.date) -> str:
    if dag == vandaag:
        return _("Vandaag")
    if dag == vandaag - datetime.timedelta(days=1):
        return _("Gisteren")
    return korte_datum(dag)


def korte_datum(dag: datetime.date) -> str:
    """ "ma 5 okt", met jaartal erachter ("zo 2 mrt 2025") als het niet dit jaar is."""
    weekdagen = (
        pgettext("tijdlijn weekdag", "ma"),
        pgettext("tijdlijn weekdag", "di"),
        pgettext("tijdlijn weekdag", "wo"),
        pgettext("tijdlijn weekdag", "do"),
        pgettext("tijdlijn weekdag", "vr"),
        pgettext("tijdlijn weekdag", "za"),
        pgettext("tijdlijn weekdag", "zo"),
    )
    maanden = (
        pgettext("tijdlijn maand", "jan"),
        pgettext("tijdlijn maand", "feb"),
        pgettext("tijdlijn maand", "mrt"),
        pgettext("tijdlijn maand", "apr"),
        pgettext("tijdlijn maand", "mei"),
        pgettext("tijdlijn maand", "jun"),
        pgettext("tijdlijn maand", "jul"),
        pgettext("tijdlijn maand", "aug"),
        pgettext("tijdlijn maand", "sep"),
        pgettext("tijdlijn maand", "okt"),
        pgettext("tijdlijn maand", "nov"),
        pgettext("tijdlijn maand", "dec"),
    )
    kort = f"{weekdagen[dag.weekday()]} {dag.day} {maanden[dag.month - 1]}"
    return kort if dag.year == timezone.localdate().year else f"{kort} {dag.year}"


def _wijze(fulfilment: str) -> str:
    """Afhalen of bezorgen in de taal van het verzoek; leeg voor een andere uitvoering."""
    sleutel = WIJZE.get(fulfilment)
    return _(sleutel) if sleutel else ""


def _euro(bedrag: Decimal) -> str:
    """Bedrag als "€ 1.234,50" met harde spatie (NL); andere talen: notatie van de taal."""
    if (get_language() or "nl")[:2] != "nl":
        return bedrag_heel(bedrag)
    return f"€ {bedrag:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
