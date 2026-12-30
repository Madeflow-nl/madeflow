"""Wijzigingen van een AI-assistent in twee stappen (ADR-0018 Regel 5, D7, D8).

``maak_voorstel`` schrijft niets aan de bestelling: het legt vast wat de AI-assistent wil en geeft
een oordeel (bewerkbaar, capaciteit). ``voer_uit`` doet het pas, eenmalig en binnen 10
minuten, als de bestelling sindsdien niet veranderde. Daarna roept het dezelfde service aan als
de backoffice (``OrderEditService``), met ``actor_type=api`` en de maker van de sleutel als
uitvoerder. Overrulen alleen met eigen scope en reden. Nooit mail, nooit status, nooit prijs; de toeslag wordt net als in de backoffice
niet herrekend (Tripwire 19 nov 2026).
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from api.models import AgentScope, AgentToken, AgentVoorstel
from core.models.audit_log import ActorType
from core.services.activity_log import log_activity
from orders.models import Order, OrderLine
from orders.services.audit import log_agent_wijziging
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError, bakker_tekst
from orders.services.order_edit import OrderEditService, _capacity_line_tuples
from orders.services.order_edit_revenue import revenue_follows_lines
from products.models import Product, ProductPrice

if TYPE_CHECKING:
    from core.models import Tenant

GELDIGHEID = timedelta(minutes=10)
MAX_AANTAL = 99
MIN_REDEN = 10
_CENT = Decimal("0.01")


class VoorstelFout(Exception):
    """Basis; ``status`` is de HTTP-status die de view teruggeeft."""

    status = 400


class VoorstelOnbekend(VoorstelFout):
    status = 404


class VoorstelNietVanDezeSleutel(VoorstelFout):
    status = 403


class VoorstelVerbruikt(VoorstelFout):
    status = 409


class BestellingGewijzigd(VoorstelFout):
    status = 409


class VoorstelVerlopen(VoorstelFout):
    status = 410


def versie_van(order: Order) -> str:
    """Vingerafdruk van status en regels; elke wijziging daarna maakt een voorstel ongeldig."""
    regels = sorted(
        (r.pk, r.product_id or 0, r.quantity, str(r.total_price))
        for r in OrderLine.objects.filter(order=order)
    )
    bron = f"{order.status}|{order.invoice_id}|{regels}"
    return hashlib.sha256(bron.encode("utf-8")).hexdigest()


def _vereis_regels(token: AgentToken) -> None:
    if not token.heeft_scope(AgentScope.BESTELLINGEN_REGELS):
        raise VoorstelNietVanDezeSleutel("Deze sleutel mag geen regels aanpassen.")


def _bestelling(tenant: Tenant, bestelnummer: str) -> Order:
    order: Order | None = Order.objects.for_tenant(tenant).filter(order_number=bestelnummer).first()
    if order is None:
        raise VoorstelOnbekend("Bestelling niet gevonden.")
    if order.is_split_parent:
        raise VoorstelFout("Een gesplitste bestelling pas je aan via de deelbestellingen.")
    if not OrderEditService.can_edit_lines(order) or order.invoice_id is not None:
        raise VoorstelFout("Deze bestelling kan niet meer worden aangepast.")
    return order


def _bestelbaar_voor_klant(order: Order, product: Product) -> bool:
    """Zelfde regel als de productkiezer: te koop in de prijsgroep van de klant (E2E 19 nov)."""
    categorie = getattr(order.customer, "price_category", None) if order.customer else None
    if categorie is None:
        return True
    return bool(
        ProductPrice.objects.filter(product=product, category=categorie, is_available=True).exists()
    )


def _capaciteit(order: Order, nieuwe_regels: list[tuple[int, int]]) -> str:
    """Leeg als het past, anders de bakkerszin (met pot en kilo's). Schrijft niets."""
    try:
        with transaction.atomic():
            validate_capacity_delta(order, nieuwe_regels)
    except CapacityError as exc:
        return bakker_tekst(exc)
    return ""


def maak_voorstel(
    *,
    tenant: Tenant,
    token: AgentToken,
    bestelnummer: str,
    product_id: int | None = None,
    regel_id: int | None = None,
    aantal: int,
    overrulen: bool = False,
    reden: str = "",
) -> dict[str, Any]:
    """Leg een voorstel vast: een product toevoegen (``product_id``) of een aantal zetten (``regel_id``).

    ``overrulen`` (capaciteitstekort toch doorzetten) vraagt de scope ``capaciteit.overrulen``
    en een reden van minstens 10 tekens (besluit 1a).
    """
    # audit: geen gebruikersactie - een voorstel wijzigt niets; uitvoeren logt wel.
    _vereis_regels(token)
    reden = reden.strip()
    if overrulen:
        if not token.heeft_scope(AgentScope.CAPACITEIT_OVERRULEN):
            raise VoorstelNietVanDezeSleutel("Deze sleutel mag geen volle dag overschrijden.")
        if len(reden) < MIN_REDEN:
            raise VoorstelFout(f"Geef een reden van minstens {MIN_REDEN} tekens.")
    if (product_id is None) == (regel_id is None):
        raise VoorstelFout("Geef een product of een regel, niet allebei.")
    if not 1 <= aantal <= MAX_AANTAL:
        raise VoorstelFout(f"Het aantal moet tussen 1 en {MAX_AANTAL} liggen.")
    order = _bestelling(tenant, bestelnummer)
    huidig = _capacity_line_tuples(order)
    if product_id is not None:
        product = (
            Product.objects.for_tenant(tenant)
            .filter(pk=product_id, is_active=True, is_archived=False, is_shipping_fee=False)
            .first()
        )
        if product is None or not _bestelbaar_voor_klant(order, product):
            raise VoorstelFout("Dit product is niet bestelbaar voor deze klant.")
        soort = AgentVoorstel.Soort.REGEL_TOEVOEGEN
        wijziging: dict[str, int] = {"product_id": product.pk, "aantal": aantal}
        omschrijving = f"{aantal} x {product.name} erbij"
        nieuwe_regels = [*huidig, (product.pk, aantal)]
    else:
        regel = (
            OrderLine.objects.filter(order=order, pk=int(regel_id or 0))
            .select_related("product")
            .first()
        )
        if regel is None or regel.product is None:
            raise VoorstelFout("Deze regel hoort niet bij de bestelling of heeft geen product.")
        if regel.quantity == aantal:
            raise VoorstelFout("Het aantal is al zo.")
        soort = AgentVoorstel.Soort.AANTAL_WIJZIGEN
        wijziging = {"regel_id": regel.pk, "aantal": aantal}
        omschrijving = f"{regel.product.name}: {regel.quantity} wordt {aantal}"
        nieuwe_regels = [
            (r.product_id, aantal if r.pk == regel.pk else r.quantity)
            for r in OrderLine.objects.filter(order=order, product__isnull=False)
        ]
    tekort = _capaciteit(order, nieuwe_regels)
    voorstel = AgentVoorstel.objects.create(
        tenant=tenant,
        token=token,
        order=order,
        soort=soort,
        wijziging=wijziging,
        versie=versie_van(order),
        overrulen=overrulen,
        reden=reden[:200] if overrulen else "",
        verloopt_op=timezone.now() + GELDIGHEID,
    )
    return {
        "voorstel_id": voorstel.pk,
        "bestelnummer": order.order_number,
        "wijziging": omschrijving,
        "verloopt_op": voorstel.verloopt_op.isoformat(),
        "capaciteit": "tekort" if tekort else "past",
        "capaciteit_melding": tekort,
        "overrulen": overrulen,
        "klant_krijgt_mail": False,
    }


def voer_uit(*, tenant: Tenant, token: AgentToken, voorstel_id: int) -> dict[str, Any]:
    """Voer een voorstel eenmalig uit onder lock; fail-closed bij elke afwijking."""
    _vereis_regels(token)
    with transaction.atomic():
        voorstel = (
            AgentVoorstel.objects.for_tenant(tenant)
            .select_for_update()
            .filter(pk=voorstel_id)
            .first()
        )
        if voorstel is None:
            raise VoorstelOnbekend("Voorstel niet gevonden.")
        if voorstel.token_id != token.pk:
            raise VoorstelNietVanDezeSleutel("Dit voorstel is van een andere sleutel.")
        if voorstel.gebruikt_op is not None:
            raise VoorstelVerbruikt("Dit voorstel is al uitgevoerd.")
        if voorstel.verloopt_op <= timezone.now():
            raise VoorstelVerlopen("Dit voorstel is verlopen; maak een nieuw voorstel.")
        order = Order.objects.for_tenant(tenant).select_for_update().get(pk=voorstel.order_id)
        if versie_van(order) != voorstel.versie:
            raise BestellingGewijzigd(
                "De bestelling is intussen gewijzigd; maak een nieuw voorstel."
            )
        if voorstel.overrulen and not token.heeft_scope(AgentScope.CAPACITEIT_OVERRULEN):
            raise VoorstelNietVanDezeSleutel("Deze sleutel mag geen volle dag meer overschrijden.")
        voorstel.gebruikt_op = timezone.now()
        voorstel.save(update_fields=["gebruikt_op"])
        _pas_toe(order, voorstel, token)
        log_agent_wijziging(
            order,
            actor_user=token.uitgegeven_door,
            sleutel=token.label,
            overrulen=voorstel.overrulen,
            reden=voorstel.reden,
        )
        log_activity(
            tenant=tenant,
            actor=token.uitgegeven_door,
            action="agent_wijziging",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"sleutel": token.label, "voorstel": voorstel.pk, **voorstel.wijziging},
        )
        order.refresh_from_db()
    return {"uitgevoerd": True, "bestelnummer": order.order_number, "totaal_incl": str(order.total)}


def _pas_toe(order: Order, voorstel: AgentVoorstel, token: AgentToken) -> None:
    with revenue_follows_lines(order):
        _wijzig_regels(order, voorstel, token)


def _wijzig_regels(order: Order, voorstel: AgentVoorstel, token: AgentToken) -> None:
    service = OrderEditService()
    maker = token.uitgegeven_door
    w = voorstel.wijziging
    if voorstel.soort == AgentVoorstel.Soort.REGEL_TOEVOEGEN:
        service.add_order_line(
            order,
            int(w["product_id"]),
            int(w["aantal"]),
            actor_user=maker,
            actor_type=ActorType.API,
            force=voorstel.overrulen,
        )
        return
    updates = [
        {
            "line_id": regel.pk,
            "quantity": int(w["aantal"]) if regel.pk == w["regel_id"] else regel.quantity,
            "price": regel.unit_price_incl_vat.quantize(_CENT),
        }
        for regel in OrderLine.objects.filter(order=order).select_related("product")
    ]
    service.update_order_lines(
        order, updates, actor_user=maker, actor_type=ActorType.API, force=voorstel.overrulen
    )
