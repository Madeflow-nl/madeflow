"""Betaalverzoek opnieuw sturen vanaf de bestelling (order-detail).

Aanleiding (11 dec 2026, KRS-2026-3221): het betaalverzoek ging uit voor EUR 45,
daarna kwam er speculaas bij en werd het totaal EUR 110. ``create_order_payment_link``
is idempotent op ``payment_link_url`` en de mail had een vaste key, dus de backoffice
kon geen nieuw verzoek sturen.

Waarheids-contract van ``stuur_betaalverzoek_opnieuw``:
- Mag alleen zolang er geen betaalde ``Payment`` is en de oude link bij Mollie
  aantoonbaar onbetaald is (server-side ``paidAt``, nooit een aanname). Blijkt de
  oude link toch betaald, dan legt ``confirm_order_paid_from_mollie`` dat vast en
  komt er geen nieuwe link.
- **Fail-closed**: lukt het archiveren van de oude link niet (Mollie-fout, timeout),
  dan blijft alles zoals het was. Er staan nooit twee betaalbare links tegelijk open.
- Na het archiveren gaan de linkvelden leeg en maakt ``create_order_payment_link``
  een nieuwe link voor het actuele totaal. De mail krijgt een key met het nieuwe
  link-id, zodat hij niet tegen de eerste mail dedupet.
- Elke stap die geld raakt wordt gelogd (``log_activity``) met het oude en nieuwe
  link-id en het bedrag; dat id is ook het vangnet voor een betaling op een
  gearchiveerde link (zie ``meld_betaling_op_gearchiveerde_link``).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.services.invoice_email import MOLLIE_PAYMENT_TIMEOUT

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from orders.models import Order

logger = get_logger(__name__)

ACTIE_OPNIEUW = "betaalverzoek_opnieuw"
ACTIE_VERSTUURD = "betaalverzoek_verstuurd"
ACTIE_GEARCHIVEERD_BETAALD = "betaling_op_gearchiveerde_link"
ACTIE_INGETROKKEN_FACTUUR = "betaallink_ingetrokken_bij_factuur"

# Uitkomsten (de view maakt er een melding van).
VERSTUURD = "verstuurd"
NIET_TOEGESTAAN = "niet_toegestaan"
AL_BETAALD = "al_betaald"
ARCHIVEREN_MISLUKT = "archiveren_mislukt"
LINK_MISLUKT = "link_mislukt"
TE_LAAT = "te_laat"

# Statussen waarin een not_paid-bestelling niet meer open is.
_AFGESLOTEN = ("completed", "cancelled", "failed", "refunded")


@dataclass(frozen=True)
class Uitkomst:
    """Resultaat van ``stuur_betaalverzoek_opnieuw``."""

    status: str
    bedrag: Decimal | None = None


def betaalverzoek_opnieuw_mogelijk(order: Order) -> bool:
    """Mag de knop "Betaalverzoek (opnieuw) sturen" op deze bestelling staan?

    Alleen bij een bestelling die nog open staat (besluit productowner "1a", 11 dec 2026):
    - ``mollie``: nog ``pending``;
    - ``not_paid``: nog niet afgerond (niet ``completed``, ``cancelled``, ``failed`` of
      ``refunded``). Een afgeronde order heeft zijn omzetdag al; daar gaat het via de
      afrekenkeuze of een factuur;
    - geen factuur (de klant betaalt dan via de factuurlink, anders dubbel betaalbaar),
      geen splitmoeder of splitkind (de omzet van een betaalde splitmoeder landt nergens)
      en geen "Geen omzet";
    - een e-mailadres, een totaal boven 0 en nog geen betaalde bestellingsbetaling (een
      betaalde bijbetaling op een wijziging telt niet, koude blik M5).
    Dit is de poort van de service; de template toont de knop alleen als dit ``True`` is.
    """
    if order.invoice_id or order.is_split_parent or order.paid_via_split_parent:
        return False
    if order.split_parent_id:
        return False
    if not order.total or order.total <= 0:
        return False
    if not order.customer_id or not order.customer.email:
        return False
    if _bestellingsbetaling_betaald(order):
        return False
    if order.payment_method == "mollie":
        open_order = order.status == "pending"
    elif order.payment_method == "not_paid":
        open_order = order.status not in _AFGESLOTEN
    else:
        return False
    # Als laatste: kost een query (omgekeerde één-op-één), alleen voor kandidaten.
    return open_order and not hasattr(order, "no_revenue")


def _bestellingsbetaling_betaald(order: Order) -> bool:
    """Een betaalde betaling voor de bestelling zelf; een bijbetaling telt niet (M5)."""
    return any(
        p.status == "paid" and getattr(p, "purpose", "order") == "order"
        for p in order.payments.all()
    )


def linkbedrag_afwijking(order: Order) -> Decimal | None:
    """Het bedrag van de openstaande betaallink als dat afwijkt van het ordertotaal.

    ``None`` als er geen open link is, de bestelling al betaald is, of het bedrag
    gelijk is. Het linkbedrag komt uit de laatste ``log_activity`` van het
    betaalverzoek (geen Mollie-call bij het tonen van de pagina); een oude link
    zonder vastgelegd bedrag geeft ``None``. Eén query, alleen bij een open link.
    """
    if not order.payment_link_url or not order.mollie_payment_link_id:
        return None
    if _bestellingsbetaling_betaald(order):
        return None
    from core.models import ActivityLog

    log = (
        ActivityLog.objects.filter(
            tenant=order.tenant,
            target_type="order",
            target_id=order.pk,
            action__in=(ACTIE_VERSTUURD, ACTIE_OPNIEUW),
        )
        .order_by("-created_at", "-pk")
        .only("changes")
        .first()
    )
    if log is None or not isinstance(log.changes, dict):
        return None
    if log.changes.get("link_id") != order.mollie_payment_link_id:
        return None
    try:
        bedrag = Decimal(str(log.changes["bedrag"]))
    except (KeyError, ArithmeticError, ValueError):
        return None
    if abs(bedrag - order.total_incl_vat) <= Decimal("0.01"):
        return None
    return bedrag


def betaalverzoek_context(order: Order) -> dict[str, Any]:
    """Context voor de betaalkaart op order-detail: knop en afwijkend linkbedrag."""
    return {
        "betaalverzoek_opnieuw_mogelijk": betaalverzoek_opnieuw_mogelijk(order),
        "betaallink_bedrag_afwijkend": linkbedrag_afwijking(order),
    }


def linkgegevens(order: Order) -> dict[str, Any]:
    """``changes`` voor de log van een verstuurd betaalverzoek: link-id en bedrag."""
    return {"link_id": order.mollie_payment_link_id or "", "bedrag": f"{order.total_incl_vat:.2f}"}


def _vervalt_bijna(order: Order) -> bool:
    """Wordt deze order binnen ``MIN_LOOPTIJD`` automatisch geannuleerd?"""
    from django.utils import timezone

    from orders.services.order_payment_link import MIN_LOOPTIJD, link_vervalt_op

    return link_vervalt_op(order) <= timezone.now() + MIN_LOOPTIJD


def _mollie_client(order: Order) -> Any:
    from mollie.api.client import Client as MollieClient

    client = MollieClient(timeout=MOLLIE_PAYMENT_TIMEOUT)
    client.set_api_key(order.tenant.mollie_api_key)
    return client


def _oude_link_betaald(client: Any, link_id: str) -> bool:
    """Heeft de oude link bij Mollie een ``paidAt``? Een fout gaat als exception omhoog."""
    return bool(client.payment_links.get(link_id).get("paidAt"))


def _archiveer(client: Any, link_id: str) -> None:
    """Archiveer de link bij Mollie (PATCH archived=true); geen 2xx = exception.

    De mollie-client kent voor payment links geen update of delete, dus de rauwe
    call (zo ook handmatig gedaan op canary, 11 dec 2026).
    """
    resp = client.perform_http_call("PATCH", f"payment-links/{link_id}", data={"archived": True})
    if not 200 <= resp.status_code < 300:
        raise RuntimeError(f"Mollie archiveren gaf HTTP {resp.status_code}")


def stuur_betaalverzoek_opnieuw(
    order: Order,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> Uitkomst:
    """Archiveer de oude betaallink, maak een nieuwe voor het actuele totaal en mail die.

    Zie het module-waarheids-contract. Draait in één transactie met een rijslot op
    de order, zodat twee kliks niet twee links maken.
    """
    from orders.models import Order as OrderModel
    from orders.services._order_confirmation_email import enqueue_order_payment_request
    from orders.services.order_payment_confirm import confirm_order_paid_from_mollie
    from orders.services.order_payment_link import create_order_payment_link

    with transaction.atomic():
        order = (
            OrderModel.objects.select_for_update()
            .select_related("tenant", "customer")
            .get(pk=order.pk, tenant=order.tenant)
        )
        if not betaalverzoek_opnieuw_mogelijk(order):
            return Uitkomst(NIET_TOEGESTAAN)

        if _vervalt_bijna(order):
            # Pending vervalt op aanmaakdatum + termijn; een nieuwe link daarna zou
            # betaalbaar blijven op een geannuleerde order (koude blik 11 dec 2026, HOOG 1).
            return Uitkomst(TE_LAAT)

        oude_link_id = order.mollie_payment_link_id or ""
        if oude_link_id:
            if not getattr(order.tenant, "mollie_api_key", ""):
                return Uitkomst(ARCHIVEREN_MISLUKT)
            try:
                client = _mollie_client(order)
                if _oude_link_betaald(client, oude_link_id):
                    # De webhook is gemist of nog onderweg: leg de betaling nu vast.
                    confirm_order_paid_from_mollie(order)
                    logger.warning(
                        "betaalverzoek_opnieuw_oude_link_betaald",
                        extra={"order_number": order.order_number, "link_id": oude_link_id},
                    )
                    return Uitkomst(AL_BETAALD)
                _archiveer(client, oude_link_id)
            except Exception:
                logger.exception(
                    "betaalverzoek_opnieuw_archiveren_mislukt",
                    extra={"order_number": order.order_number, "link_id": oude_link_id},
                )
                return Uitkomst(ARCHIVEREN_MISLUKT)

        order.payment_link_url = ""
        order.mollie_payment_link_id = None
        # audit: de gebruikersactie logt hieronder (betaalverzoek_opnieuw).
        order.save(update_fields=["payment_link_url", "mollie_payment_link_id", "updated_at"])

        nieuwe_url = create_order_payment_link(order)
        log_activity(
            tenant=order.tenant,
            actor=actor,
            action=ACTIE_OPNIEUW,
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={
                **linkgegevens(order),
                "oude_link_id": oude_link_id,
                "gelukt": bool(nieuwe_url),
            },
            request=request,
        )
        if not nieuwe_url:
            return Uitkomst(LINK_MISLUKT)

        enqueue_order_payment_request(order, link_id=order.mollie_payment_link_id or "")
        return Uitkomst(VERSTUURD, bedrag=order.total_incl_vat)


class LinkNietDicht(Exception):
    """De open betaallink kon niet bij Mollie worden ingetrokken."""


def sluit_open_link_voor_factuur(order: Order) -> None:
    """Trek de open order-betaallink in voordat ``order`` gefactureerd wordt.

    Na het factureren betaalt de klant via de factuurlink. Bleef de orderlink open,
    dan was de bestelling langs twee wegen te betalen, en een factuurbetaling ziet de
    order-webhook niet als order-Payment: geen dubbel-alert (Hertest 2, besluit productowner
    11 dec 2026). Zelfde archiveerpad als de knop:
    - geen link, of de bestelling is al betaald: niets te doen;
    - link bij Mollie al betaald: de betaling vastleggen (``confirm_order_paid_from_mollie``),
      dan is de factuur een kopiebon;
    - onbetaald: archiveren, velden leeg, activiteit.
    Lukt dat niet (geen sleutel, Mollie-fout), dan ``LinkNietDicht``: de aanroeper
    factureert dan niet (fail-closed). Verwacht een vergrendelde order in een transactie.
    """
    from orders.services.order_payment_confirm import confirm_order_paid_from_mollie

    link_id = order.mollie_payment_link_id or ""
    if not link_id or _bestellingsbetaling_betaald(order):
        return
    if not getattr(order.tenant, "mollie_api_key", ""):
        raise LinkNietDicht(order.order_number)
    try:
        client = _mollie_client(order)
        if _oude_link_betaald(client, link_id):
            confirm_order_paid_from_mollie(order)
            return
        _archiveer(client, link_id)
    except Exception as exc:
        logger.exception(
            "betaallink_intrekken_bij_factuur_mislukt",
            extra={"order_number": order.order_number, "link_id": link_id},
        )
        raise LinkNietDicht(order.order_number) from exc

    order.payment_link_url = ""
    order.mollie_payment_link_id = None
    # audit: activiteit hieronder (betaallink_ingetrokken_bij_factuur).
    order.save(update_fields=["payment_link_url", "mollie_payment_link_id", "updated_at"])
    log_activity(
        tenant=order.tenant,
        actor=None,
        action=ACTIE_INGETROKKEN_FACTUUR,
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        # oude_link_id: het vangnet van de webhook herkent een late betaling hieraan.
        changes={"oude_link_id": link_id, "reden": "gefactureerd"},
    )


def meld_betaling_op_gearchiveerde_link(mollie_id: str) -> bool:
    """Vangnet: een webhook voor een link die bij geen order meer hoort.

    Na "opnieuw sturen" is de oude link gearchiveerd, maar een klant die de pagina
    al open had kan er in een randgeval toch op betalen. De webhook vindt dan geen
    order meer. Zoek het id op in de log van ``betaalverzoek_opnieuw``; staat hij
    daar en heeft Mollie een ``paidAt``, dan luid melden (error-log, alert voor de
    bakker en activiteit op de order) zodat het geld niet stil verdwijnt. Boekt
    niets: de bakker beslist.
    Retourneert of er zo'n betaling is gemeld.
    """
    from core.models import ActivityLog
    from orders.models import Order

    log = (
        # tenant-unscoped: webhook kent alleen het provider-id; de order hieronder
        # wordt op tenant van deze log gezocht.
        ActivityLog.objects.filter(
            action__in=(ACTIE_OPNIEUW, ACTIE_INGETROKKEN_FACTUUR),
            changes__oude_link_id=mollie_id,
        )
        .select_related("tenant")
        .order_by("-created_at")
        .first()
    )
    if log is None:
        return False
    order = Order.objects.for_tenant(log.tenant).filter(pk=log.target_id).first()
    if order is None or not getattr(log.tenant, "mollie_api_key", ""):
        return False
    try:
        link = _mollie_client(order).payment_links.get(mollie_id)
        if not link.get("paidAt"):
            return False
    except Exception:
        logger.exception(
            "betaling_gearchiveerde_link_controle_mislukt",
            extra={"order_number": order.order_number, "link_id": mollie_id},
        )
        return False
    logger.error(
        "order_paid_on_archived_link",
        extra={"order_number": order.order_number, "order_id": order.pk, "link_id": mollie_id},
    )
    # Alert voor de bakker, niet alleen Sentry (koude blik 11 dec 2026, MIDDEL 4): een
    # betaling die tussen de paidAt-controle en het archiveren binnenkwam.
    from orders.services.order_payment_confirm import _betaald_bedrag, _meld_bakker

    _meld_bakker(order, _betaald_bedrag(link, order))
    log_activity(
        tenant=log.tenant,
        actor=None,
        action=ACTIE_GEARCHIVEERD_BETAALD,
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        changes={"link_id": mollie_id},
    )
    return True
