"""Lijst "Mislukte bestelpogingen": wie probeerde te bestellen en bij wie lukte het niet.

Leeskant van lijst B uit ``docs/plans/PLAN_KLANT_TIJDLIJN.md``. Bron: de
``bestelpoging_geweigerd``-rijen die ``orders/services/bestelpoging_log.py`` vastlegt
(bekende klanten én gasten, na het botfilter); ``bestelpoging_bot``-rijen tellen alleen
mee in de teller onderaan. Een poging krijgt "Daarna alsnog besteld" als er binnen een
uur een order met hetzelfde e-mailadres volgde, binnen dezelfde tenant.

Hooguit vijf queries, ongeacht het aantal pogingen: pogingen, bot-teller, klanten,
productnamen en de alsnog-check (één query over het hele tijdvenster).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from core.constants import ORDER_STATUS_CANCELLED, ORDER_STATUS_FAILED
from core.models import ActivityLog
from customers.models import Customer
from customers.services.customer_timeline import korte_datum, mandje_zin
from orders.models import Order
from orders.services.bestelpoging_log import ACTIE_BOT, ACTIE_GEWEIGERD
from products.models import Product

if TYPE_CHECKING:
    from core.models import Tenant

PERIODE_VANDAAG = "vandaag"
PERIODE_WEEK = "week"
PERIODE_ALLES = "alles"
PERIODES: dict[str, str] = {
    PERIODE_VANDAAG: gettext_noop("Vandaag"),
    PERIODE_WEEK: gettext_noop("Deze week"),
    PERIODE_ALLES: gettext_noop("Alles"),
}
MAX_POGINGEN = 100
ALSNOG_VENSTER = datetime.timedelta(hours=1)

REDEN_ZINNEN: dict[str, str] = {
    "botcontrole": gettext_noop("De beveiligingscontrole lukte niet."),
    "capaciteit": gettext_noop("Er was niet genoeg ruimte meer op die dag."),
    "tijdslot_vol": gettext_noop("Het gekozen tijdsblok was vol."),
    "dag_niet_mogelijk": gettext_noop("Die dag kon niet meer."),
    "validatie": gettext_noop("De gegevens klopten niet."),
    "overig": gettext_noop("De bestelling werd geweigerd."),
}
TIJD_EN_MANDJE = "{wanneer} · {mandje}"
PRODUCT_REGEL = "{aantal}x {naam}"
ONBEKEND_PRODUCT = gettext_noop("Product dat niet meer bestaat")


@dataclass(frozen=True)
class Poging:
    """Eén mislukte bestelpoging zoals de lijst hem toont."""

    tijd: datetime.datetime
    naam: str
    email: str
    telefoon: str
    bekende_klant: bool
    tijdlijn_url: str
    regel: str
    reden: str
    producten: tuple[str, ...]
    alsnog_besteld: bool


@dataclass(frozen=True)
class MisluktePogingen:
    """De pogingen in de periode (nieuwste boven) plus de teller weggefilterde bots."""

    pogingen: list[Poging]
    bots: int
    afgekapt: bool


def mislukte_pogingen(tenant: Tenant, *, periode: str = PERIODE_WEEK) -> MisluktePogingen:
    """Mislukte bestelpogingen van echte mensen binnen ``tenant`` in ``periode``.

    Contract: alles is tenant-gescopet (pogingen, klanten, producten, orders).
    ``periode`` is een sleutel uit ``PERIODES``; onbekend wordt ``week``. Hooguit
    ``MAX_POGINGEN`` pogingen (``afgekapt`` zegt of er meer waren). Hooguit vijf queries.
    """
    vanaf = _begin_van(periode)
    basis = ActivityLog.objects.for_tenant(tenant)
    if vanaf is not None:
        basis = basis.filter(created_at__gte=vanaf)
    logs = list(
        basis.filter(action=ACTIE_GEWEIGERD).order_by("-created_at", "-id")[: MAX_POGINGEN + 1]
    )
    bots = basis.filter(action=ACTIE_BOT).count()
    afgekapt = len(logs) > MAX_POGINGEN
    logs = logs[:MAX_POGINGEN]
    klanten = _klanten(tenant, logs)
    namen = _productnamen(tenant, logs)
    pogingen = [_poging(log, klanten.get(_klant_id(log) or 0), namen) for log in logs]
    besteld = _alsnog_besteld(tenant, pogingen)
    return MisluktePogingen(
        pogingen=[
            replace(p, alsnog_besteld=True) if i in besteld else p for i, p in enumerate(pogingen)
        ],
        bots=bots,
        afgekapt=afgekapt,
    )


def _begin_van(periode: str) -> datetime.datetime | None:
    if periode == PERIODE_ALLES:
        return None
    vandaag = timezone.localdate()
    dag = (
        vandaag
        if periode == PERIODE_VANDAAG
        else vandaag - datetime.timedelta(days=vandaag.weekday())
    )
    return timezone.make_aware(datetime.datetime.combine(dag, datetime.time.min))


def _klant_id(log: ActivityLog) -> int | None:
    return log.target_id if log.target_type == "customer" else None


def _klanten(tenant: Tenant, logs: list[ActivityLog]) -> dict[int, Customer]:
    ids = {klant_id for log in logs if (klant_id := _klant_id(log)) is not None}
    if not ids:
        return {}
    return {c.pk: c for c in Customer.objects.for_tenant(tenant).filter(pk__in=ids)}


def _productnamen(tenant: Tenant, logs: list[ActivityLog]) -> dict[int, str]:
    ids = {int(r["product_id"]) for log in logs for r in (log.changes or {}).get("regels", [])}
    if not ids:
        return {}
    return dict(Product.objects.for_tenant(tenant).filter(pk__in=ids).values_list("pk", "name"))


def _poging(log: ActivityLog, klant: Customer | None, namen: dict[int, str]) -> Poging:
    changes: dict[str, Any] = log.changes or {}
    regels = tuple((int(r["product_id"]), int(r["aantal"])) for r in changes.get("regels", []))
    email = changes.get("email") or (klant.email if klant else "")
    wanneer = f"{korte_datum(timezone.localtime(log.created_at).date())} {timezone.localtime(log.created_at):%H:%M}"
    return Poging(
        tijd=log.created_at,
        naam=(klant.name if klant else "") or changes.get("naam") or email,
        email=email,
        telefoon=changes.get("telefoon") or (klant.phone if klant else "") or "",
        bekende_klant=klant is not None,
        tijdlijn_url=(
            f"{reverse('customers:detail', args=[klant.pk])}?tab=tijdlijn" if klant else ""
        ),
        regel=(
            TIJD_EN_MANDJE.format(wanneer=wanneer, mandje=mandje_zin(regels, changes))
            if regels
            else wanneer
        ),
        reden=_reden(changes),
        producten=tuple(
            PRODUCT_REGEL.format(aantal=aantal, naam=namen.get(pid, gettext(ONBEKEND_PRODUCT)))
            for pid, aantal in regels
        ),
        alsnog_besteld=False,
    )


def _reden(changes: dict[str, Any]) -> str:
    """De reden in gewone taal; bij validatie of capaciteit de foutzin die de klant zag."""
    reden = changes.get("reden", "overig")
    melding = (changes.get("melding") or "").strip()
    if reden in ("validatie", "capaciteit") and melding:
        return melding
    return gettext(REDEN_ZINNEN.get(reden, REDEN_ZINNEN["overig"]))


def _alsnog_besteld(tenant: Tenant, pogingen: list[Poging]) -> set[int]:
    """Indexen van pogingen waarna binnen een uur een order met hetzelfde e-mailadres kwam.

    Een geannuleerde of mislukte order (bv. betaling afgebroken) telt niet: dan is er
    juist níet besteld.
    """
    emails = {p.email.lower() for p in pogingen if p.email}
    if not emails:
        return set()
    eerste = min(p.tijd for p in pogingen)
    laatste = max(p.tijd for p in pogingen) + ALSNOG_VENSTER
    orders = (
        Order.objects.for_tenant(tenant)
        .annotate(email_klein=Lower("customer__email"))
        .filter(email_klein__in=emails, created_at__gt=eerste, created_at__lte=laatste)
        .exclude(status__in=(ORDER_STATUS_CANCELLED, ORDER_STATUS_FAILED))
        .values_list("email_klein", "created_at")
    )
    per_email: dict[str, list[datetime.datetime]] = {}
    for email, moment in orders:
        per_email.setdefault(email, []).append(moment)
    return {
        i
        for i, p in enumerate(pogingen)
        if any(
            p.tijd < moment <= p.tijd + ALSNOG_VENSTER
            for moment in per_email.get(p.email.lower(), [])
        )
    }
