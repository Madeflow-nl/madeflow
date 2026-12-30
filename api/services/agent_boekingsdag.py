"""Boekingsdagen voor een eigen website: bezette dagen lezen en een vrije dag dichtzetten.

Aanleiding: de workshopbon op korenschoof.example (14 dec 2026). Die pagina boekt een zondag van de
privéworkshop buiten de webshop om; de webshop en de pagina mogen één zondag nooit allebei
verkopen. De websitesleutel (scope ``boekingsdag.dichtzetten``) staat alleen, ziet geen
bestellingen, namen of prijzen en kan een dag alleen dichtzetten, nooit openzetten.

Eén boeking per dag, afgedwongen in de code en niet via de daglimiet-instelling (koude blik
H1, 14 dec 2026): een dag met één niet-geannuleerde bestelling van het product is bezet, ook
zonder of met een hogere daglimiet.

- ``bezette_dagen``: per dag waarop het product te koop is: bezet bij een bestelling
  (``get_ordered_quantity``) of als de cap-motor de dag vol noemt (bijv. daglimiet 0).
- ``dichtzetten``: altijd onder de grendel van de capacity-root of de pot (dezelfde rij als de
  muur bij het plaatsen van een bestelling, ``_lock_capacity_row``), zonder snelpad: tellen,
  de cap-motor laten toetsen en dan de daglimiet op 0 zetten via
  ``set_daily_capacity_override``, in één transactie. 200 = de dag is van de aanroeper,
  409 = al bezet of al dicht.

De sleutel hoort bij precies één boekingsproduct (``AgentToken.boekingsproduct``), zet hooguit
``MAX_PER_DAG`` dagen per kalenderdag dicht (429) en elke dichtzetting mailt de eigenaren
(koude blik M2: een gelekte sleutel zet zo niet ongemerkt een jaar aan zondagen dicht).
"""

from __future__ import annotations

import datetime
import time
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from api.models import AgentLogboek, AgentToken
from api.services import agent_logboek
from core.models import TenantStaff
from core.services.activity_log import log_activity
from products.models import Product
from products.services.availability import (
    _lock_capacity_row,
    check_and_reserve,
    get_bulk_availability,
)
from products.services.capacity_counting import get_ordered_quantity
from products.services.capacity_override import set_daily_capacity_override
from products.services.dough_layer import active_pool_id_for

DOMEIN = "boekingsdag"
MAX_VENSTER_DAGEN = 400
MAX_DAGEN = 60  # kandidaat-dagen per leesvraag; elke dag kost een vast aantal queries
MAX_VOORUIT_DAGEN = 400
# Nakijken na het dichtzetten: de webshop-checkout houdt de grendel alleen tijdens de toets,
# niet tot de bestelling is weggeschreven. Een bestelling die net vóór onze daglimiet 0 de
# toets passeerde, staat na deze pauze in de tabel; dan krijgt de webshop de dag (409).
NAKIJKEN_SECONDEN = 2.0
WEBSHOP_TEGELIJK = "webshop_tegelijk"
MAX_PER_DAG = (
    3  # dichtzettingen per sleutel per kalenderdag; de bonpagina doet er een paar per week
)


class BoekingsdagFout(Exception):
    """De vraag of actie mag niet; ``status`` is de HTTP-status voor de aanroeper."""

    def __init__(self, melding: str, status: int = 409, reden: str = "") -> None:
        super().__init__(melding)
        self.status = status
        self.reden = reden


@dataclass(frozen=True)
class Dichtgezet:
    product_id: int
    datum: datetime.date
    oude_limiet: int | None


def _boekingsproduct(token: AgentToken, product_id: int) -> Product:
    """Alleen het eigen product van de sleutel, van de eigen tenant, nog een boeking (anders 404)."""
    if token.boekingsproduct_id is None or product_id != token.boekingsproduct_id:
        raise BoekingsdagFout("Geen boekingsproduct van deze sleutel.", 404)
    product: Product | None = (
        Product.objects.for_tenant(token.tenant)
        .select_related("parent")
        .filter(pk=product_id, is_archived=False)
        .first()
    )
    if product is None or not product.boeking_effectief:
        raise BoekingsdagFout("Geen boekingsproduct van deze sleutel.", 404)
    return product


def _bezet(product: Product, dag: datetime.date, token: AgentToken) -> bool:
    """Eén boeking per dag: een bestelling, of de cap-motor noemt de dag vol (daglimiet 0)."""
    if get_ordered_quantity(product, dag, token.tenant) >= 1:
        return True
    info = get_bulk_availability([product.pk], dag, token.tenant).get(product.pk)
    return info is not None and info.is_sold_out


def bezette_dagen(
    token: AgentToken, product_id: int, van: datetime.date, tot: datetime.date
) -> dict[str, object]:
    """Dagen in [van, tot] waarop het product te koop is, met per dag vrij of bezet.

    Contract: ``tot - van`` hooguit ``MAX_VENSTER_DAGEN``; hooguit ``MAX_DAGEN`` kandidaat-dagen
    (anders 400). Een dag is ``bezet`` als de cap-motor hem uitverkocht noemt: een bestelling die
    de plek vult, of een daglimiet 0. Geeft alleen datums, nooit bestellingen of namen.
    """
    if tot < van or (tot - van).days > MAX_VENSTER_DAGEN:
        raise BoekingsdagFout(f"Venster van hooguit {MAX_VENSTER_DAGEN} dagen.", 400)
    product = _boekingsproduct(token, product_id)
    kandidaten = []
    dag = van
    while dag <= tot:
        if product.is_available_on(dag):
            kandidaten.append(dag)
            if len(kandidaten) > MAX_DAGEN:
                raise BoekingsdagFout(f"Hooguit {MAX_DAGEN} dagen per vraag.", 400)
        dag += datetime.timedelta(days=1)
    bezet: list[str] = []
    vrij: list[str] = []
    for dag in kandidaten:
        (bezet if _bezet(product, dag, token) else vrij).append(dag.isoformat())
    return {"product_id": product.pk, "bezet": bezet, "vrij": vrij}


def dichtzetten(
    token: AgentToken,
    product_id: int,
    datum: datetime.date,
    reden: str,
    ip: str | None = None,
) -> Dichtgezet:
    """Zet een vrije dag van een boekingsproduct dicht (daglimiet 0); race-safe.

    Contract: alleen een boekingsproduct van de sleuteltenant (404), alleen een dag in de
    toekomst binnen ``MAX_VOORUIT_DAGEN`` waarop het product te koop is (400). Onder de grendel
    van de capacity-root: past er geen 1 meer bij (bestelling, of al dicht), dan 409 en
    verandert er niets; anders daglimiet 0. Elke uitkomst komt in het beveiligde logboek,
    een echte wijziging ook in het activiteitenlog (via ``set_daily_capacity_override``) met
    het sleutellabel en de reden.
    """
    product = _boekingsproduct(token, product_id)
    vandaag = timezone.localdate()
    if datum <= vandaag or (datum - vandaag).days > MAX_VOORUIT_DAGEN:
        raise BoekingsdagFout("Kies een dag in de toekomst, hooguit ruim een jaar vooruit.", 400)
    if not product.is_available_on(datum):
        raise BoekingsdagFout("Op deze dag is dit product niet te boeken.", 400)
    object_id = f"{product.pk}:{datum.isoformat()}"
    root = product.capacity_root
    oud: int | None = None
    beschikbaar: int | None = None
    with transaction.atomic():
        # Altijd de grendel, ook zonder cap-laag: geen snelpad zoals in check_and_reserve.
        _lock_capacity_row(root, active_pool_id_for(root, token.tenant))
        # Plafond onder de grendel: de sleutel hangt aan één product, dus deze grendel
        # serialiseert al zijn verzoeken en een burst telt echt tot MAX_PER_DAG.
        vol = _vandaag_dichtgezet(token) >= MAX_PER_DAG
        besteld = get_ordered_quantity(product, datum, token.tenant)
        ok = not vol and besteld == 0
        if ok:
            ok, beschikbaar = check_and_reserve(product, datum, token.tenant, 1, vergrendel=False)
        if ok:
            oud = _zet_dicht(token, product, datum, reden, beschikbaar, object_id, ip)
            transaction.on_commit(lambda: _meld_eigenaren(token, root, datum, reden))
    if not ok:
        # Buiten de transactie: de weigering moet in het logboek blijven staan.
        _log(token, object_id, None, AgentLogboek.Uitkomst.GEWEIGERD, ip, reden)
        if vol:
            raise BoekingsdagFout(
                f"Deze sleutel zette vandaag al {MAX_PER_DAG} dagen dicht; morgen weer.", 429
            )
        raise BoekingsdagFout("Deze dag is al bezet of dicht.", 409)
    _kijk_na(token, product, datum, object_id, ip, reden)
    return Dichtgezet(product_id=product.pk, datum=datum, oude_limiet=oud)


def _vandaag_dichtgezet(token: AgentToken) -> int:
    begin = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    aantal: int = (
        AgentLogboek.objects.for_tenant(token.tenant)
        .filter(
            sleutel_id=token.pk,
            tool="boekingsdag_dicht",
            uitkomst=AgentLogboek.Uitkomst.GELUKT,
            tijd__gte=begin,
        )
        .count()
    )
    return aantal


def _meld_eigenaren(token: AgentToken, product: Product, datum: datetime.date, reden: str) -> None:
    """Mail de eigenaren bij elke dichtzetting: wat, wanneer, welke sleutel, en hoe terug."""
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email

    tenant = token.tenant
    onderwerp = f"{product.name} op {datum.strftime('%d-%m-%Y')} dichtgezet via je website"
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": onderwerp,
            "preheader": onderwerp,
            "product": product.name,
            "datum": datum,
            "reden": reden,
            "label": token.label,
            "prefix": token.prefix,
        }
    )
    owners = (
        TenantStaff.objects.for_tenant(tenant)
        .filter(is_active=True, role=TenantStaff.ROLE_OWNER, user__is_active=True)
        .select_related("user")
    )
    for staff in owners:
        if staff.user.email:
            send_email(
                template_name="emails/agent_boekingsdag_dicht.html",
                context=context,
                recipient_email=staff.user.email,
                subject=onderwerp,
                tenant=tenant,
                email_type="agent_boekingsdag_dicht",
            )


def _kijk_na(
    token: AgentToken,
    product: Product,
    datum: datetime.date,
    object_id: str,
    ip: str | None,
    reden: str,
) -> None:
    """Na de pauze opnieuw tellen; kwam er een bestelling bij, dan is de dag van de webshop.

    De daglimiet blijft 0: de dag is door die bestelling toch al vol. De aanroeper boekt niet
    en meldt het (409 met ``reden`` ``webshop_tegelijk``).
    """
    time.sleep(NAKIJKEN_SECONDEN)
    # Onder de grendel stond er 0; elke bestelling nu is er een die door de toets glipte.
    if get_ordered_quantity(product, datum, token.tenant) == 0:
        return
    _log(token, object_id, {"besteld": 0}, AgentLogboek.Uitkomst.GEWEIGERD, ip, reden)
    raise BoekingsdagFout(
        "Er kwam tegelijk een webshopboeking binnen voor deze dag.", 409, WEBSHOP_TEGELIJK
    )


def _zet_dicht(
    token: AgentToken,
    product: Product,
    datum: datetime.date,
    reden: str,
    beschikbaar: int | None,
    object_id: str,
    ip: str | None,
) -> int | None:
    """Binnen de grendel: daglimiet 0, activiteitenregel en logboekregel; geeft de oude limiet."""
    oud = set_daily_capacity_override(product, datum, 0, token.tenant, None)
    log_activity(
        tenant=token.tenant,
        actor=None,
        action="agent_boekingsdag_dicht",
        target_type="product",
        target_id=product.capacity_root.pk,
        target_label=product.capacity_root.name,
        changes={
            "datum": datum.isoformat(),
            "sleutel": token.label,
            "reden": reden,
            "vrij_was": beschikbaar,
        },
    )
    _log(token, object_id, {"daglimiet": oud}, AgentLogboek.Uitkomst.GELUKT, ip, reden)
    return oud


def _log(
    token: AgentToken,
    object_id: str,
    voor: dict[str, object] | None,
    uitkomst: str,
    ip: str | None,
    reden: str,
) -> None:
    agent_logboek.schrijf(
        token.tenant,
        agent_logboek.Regel(
            tool="boekingsdag_dicht",
            domein=DOMEIN,
            uitkomst=uitkomst,
            sleutel_id=token.pk,
            sleutel_label=token.label,
            maker_id=token.uitgegeven_door_id,
            ip=ip,
            object_type="products.DailyCapacityOverride",
            object_id=object_id,
            voor=voor,
            na={"daglimiet": 0} if uitkomst == AgentLogboek.Uitkomst.GELUKT else None,
            extra={"reden": reden},
        ),
    )
