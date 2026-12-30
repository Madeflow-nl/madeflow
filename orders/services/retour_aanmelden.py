"""Klant meldt een retour aan vanaf de statuspagina (docs/features/retour.md, Aanmelden).

Fail-closed: elke regel wordt hier opnieuw getoetst (eigen order, retourneerbaar,
niet meer dan gekocht min eerder aangemeld), onder een row-lock op de order zodat twee
gelijktijdige aanmeldingen samen nooit boven het gekochte aantal komen. Een code wordt
alleen verbruikt als de hele aanmelding slaagt (één transactie).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext, pgettext

from core.constants import ORDER_STATUS_COMPLETED, ORDER_STATUS_READY_SHIPPING
from core.services.activity_log import log_activity
from orders.models import Order, Retour, RetourCode, RetourRegel, RetourStatus
from orders.services.retourcode import retourcode_digest

if TYPE_CHECKING:
    from core.models import Tenant

RETOUR_ORDERSTATUSSEN = (ORDER_STATUS_READY_SHIPPING, ORDER_STATUS_COMPLETED)


class RetourGeweigerd(ValueError):
    """Aanmelding geweigerd; de tekst is een hele zin voor de klant."""


class OrderNietGevonden(RetourGeweigerd):
    pass


def nog_te_retourneren(order: Order, regels: Sequence[Any] | None = None) -> dict[int, int]:
    """Per orderregel-id: gekocht min al aangemeld (lopende, niet-geannuleerde retouren)."""
    aangemeld = dict(
        RetourRegel.objects.filter(retour__order=order, retour__tenant=order.tenant_id)
        .exclude(retour__status=RetourStatus.GEANNULEERD)
        .values_list("orderregel_id")
        .annotate(n=Sum("aantal"))
    )
    lijst: Sequence[Any] = list(order.lines.all()) if regels is None else regels
    return {regel.pk: max(regel.quantity - aangemeld.get(regel.pk, 0), 0) for regel in lijst}


def retour_statuslabel(retour: Retour) -> str:
    """Statuswoord van een retour voor de klant, in de actieve taal (75T004).

    Het geld-feit staat op de creditfactuur: "Terugbetaald" pas als het echt terug is.
    """
    if retour.creditfactuur is not None:
        geld = retour.creditfactuur.credit_refund_status
        if geld == "refunded":
            return pgettext("retourstatus", "Terugbetaald")
        if geld == "refund_running":
            return gettext("Terugbetaling loopt")
    labels: dict[str, str] = {
        RetourStatus.AANGEMELD: pgettext("retourstatus", "Aangemeld"),
        RetourStatus.BETAALD: pgettext("retourstatus", "Betaald"),
        RetourStatus.LABEL_VERSTUURD: pgettext("retourstatus", "Label verstuurd"),
        RetourStatus.ONDERWEG: pgettext("retourstatus", "Onderweg"),
        RetourStatus.ONTVANGEN: pgettext("retourstatus", "Ontvangen"),
        RetourStatus.TERUGBETAALD: pgettext("retourstatus", "Terugbetaald"),
    }
    return labels.get(retour.status) or retour.get_status_display()


def via_vervoerder_verstuurd(order: Order) -> bool:
    """Ging de bestelling via een actieve vervoerder-koppeling de deur uit (heen-zending met id)?

    Zonder heen-zending kan er geen retourlabel komen (parent ontbreekt); dan is aanmelden
    via de webshop niet mogelijk en mag de klant ook niets betalen.
    """
    from integrations.models import Zending

    return bool(
        Zending.objects.filter(
            tenant=order.tenant_id, order=order, richting="heen", koppeling__is_active=True
        )
        .exclude(extern_id="")
        .exists()
    )


def _lopende_retour(retour: Retour) -> dict[str, Any]:
    """Eén lopende retour voor de klant: status, betaalbaar, en het label zodra het er is."""
    zending = retour.zending
    label = zending.label_pdf if zending is not None and zending.label_pdf else None
    return {
        "id": retour.pk,
        "status": retour.status,
        "status_label": retour_statuslabel(retour),
        "kan_betalen": retour.status == RetourStatus.AANGEMELD and not retour.gratis,
        "label_url": label.url if label and retour.status == RetourStatus.LABEL_VERSTUURD else "",
    }


def retour_stand(order: Order) -> dict[str, Any] | None:
    """Wat het retourformulier op de statuspagina mag tonen; ``None`` buiten post.

    Alleen regels die nog terug kunnen (retourneerbaar, geen verzendproduct, ruimte
    over) en de lopende retouren met hun statuswoord. Regels pas vanaf verzonden.
    """
    # audit: geen gebruikersactie - readonly weergave voor de klant
    if not order.shipping_method or order.fulfilment_type != "delivery":
        return None
    lopend = [
        _lopende_retour(r)
        for r in Retour.objects.filter(tenant=order.tenant_id, order=order)
        .exclude(status=RetourStatus.GEANNULEERD)
        .select_related("zending", "creditfactuur")
        .order_by("aangemeld_op")
    ]
    if order.status not in RETOUR_ORDERSTATUSSEN or not via_vervoerder_verstuurd(order):
        return {"mogelijk": False, "regels": [], "lopend": lopend}
    orderregels = list(order.lines.select_related("product"))
    ruimte = nog_te_retourneren(order, orderregels)
    regels = [
        {
            "orderregel_id": regel.pk,
            "naam": regel.product.name,
            "max": ruimte[regel.pk],
            "image_url": str(regel.product.image.url) if regel.product.image else "",
        }
        for regel in orderregels
        if regel.product is not None
        and regel.product.retourneerbaar
        and not regel.product.is_shipping_fee
        and ruimte[regel.pk] > 0
    ]
    return {"mogelijk": bool(regels), "regels": regels, "lopend": lopend}


def _toets_regels(order: Order, regels: Sequence[tuple[int, int]]) -> None:
    if not regels:
        raise RetourGeweigerd(gettext("Kies minstens één product om terug te sturen."))
    lijst = list(order.lines.select_related("product"))
    orderregels = {r.pk: r for r in lijst}
    ruimte = nog_te_retourneren(order, lijst)
    for regel_id, aantal in regels:
        regel = orderregels.get(regel_id)
        if regel is None or aantal <= 0:
            raise RetourGeweigerd(gettext("Een gekozen product hoort niet bij deze bestelling."))
        product = regel.product
        if product is None or not product.retourneerbaar or product.is_shipping_fee:
            raise RetourGeweigerd(gettext("Een gekozen product kun je niet terugsturen."))
        if aantal > ruimte.get(regel_id, 0):
            raise RetourGeweigerd(
                gettext("Je kunt van %(naam)s niet meer terugsturen dan je hebt gekocht.")
                % {"naam": product.name}
            )


def _verbruik_code(tenant: Tenant, order: Order, code: str) -> RetourCode:
    digest = retourcode_digest(tenant, code)
    gevonden = (
        RetourCode.objects.for_tenant(tenant)
        .select_for_update()
        .filter(code_digest=digest, order=order)
        .first()
        if digest
        else None
    )
    if (
        gevonden is None
        or gevonden.gebruikt_op is not None
        or gevonden.geldig_tot <= timezone.now()
    ):
        raise RetourGeweigerd(gettext("Deze retourcode klopt niet, is verlopen of is al gebruikt."))
    gevonden.gebruikt_op = timezone.now()
    gevonden.save(update_fields=["gebruikt_op"])
    return gevonden  # type: ignore[no-any-return]


def maak_retour(
    tenant: Tenant,
    order: Order,
    regels: Sequence[tuple[int, int]],
    *,
    reden: str = "",
    retourcode: RetourCode | None = None,
) -> Retour:
    """Maak de ``Retour`` met regels op een al gelockte en getoetste order.

    Geen toetsing, geen mail, geen logregel: dat doet de aanroeper (``meld_retour_aan`` of
    ``leg_herroeping_vast``). Gratis met code: niets te betalen, meteen door naar het label.
    """
    # audit: geen gebruikersactie - de aanroeper logt (retour_aangemeld of herroeping_ontvangen)
    retour = Retour.objects.create(
        tenant=tenant,
        order=order,
        reden=reden[:1000],
        gratis=retourcode is not None,
        code=retourcode,
        status=RetourStatus.BETAALD if retourcode is not None else RetourStatus.AANGEMELD,
    )
    RetourRegel.objects.bulk_create(
        RetourRegel(retour=retour, orderregel_id=regel_id, aantal=aantal)
        for regel_id, aantal in regels
    )
    return retour


def meld_retour_aan(
    tenant: Tenant, token: str, regels: Sequence[tuple[int, int]], reden: str, code: str = ""
) -> Retour:
    """Maak een ``Retour`` met regels voor de order achter ``token`` binnen ``tenant``.

    Binnen de bedenktijd en zonder code legt "Iets terugsturen" eerst een herroeping vast
    (besluit 6b: twee ingangen, één motor) met de retour eraan; de klant krijgt dan de
    ontvangstbevestiging van de herroeping in plaats van ``retour_aangemeld``. Met een code
    van de bakker of buiten de bedenktijd: een gewone retour, zoals altijd.
    """
    from orders.services.bedenktijd import bedenktijd_open

    gevonden = Order.get_by_tracking_token(token, tenant=tenant)
    if gevonden is None:
        raise OrderNietGevonden(gettext("Deze bestelling bestaat niet."))
    with transaction.atomic():
        order = Order.objects.for_tenant(tenant).select_for_update().get(pk=gevonden.pk)
        if order.status not in RETOUR_ORDERSTATUSSEN or not order.shipping_method:
            raise RetourGeweigerd(
                gettext("Je kunt pas iets terugsturen als je bestelling is verzonden.")
            )
        if not via_vervoerder_verstuurd(order):
            raise RetourGeweigerd(
                gettext(
                    "Terugsturen via de webshop kan bij deze bestelling niet. "
                    "Neem contact op met de bakkerij."
                )
            )
        _toets_regels(order, regels)
        if not code and bedenktijd_open(order):
            retour = _retour_via_herroeping(tenant, order, regels, reden)
        else:
            retour = _gewone_retour(tenant, order, regels, reden, code)
        _log_retour_aangemeld(tenant, order, retour, len(regels))
    return retour


def _retour_via_herroeping(
    tenant: Tenant, order: Order, regels: Sequence[tuple[int, int]], reden: str
) -> Retour:
    """Herroeping (bron Iets terugsturen) met de retour eraan, op de al gelockte order."""
    from orders.models import HerroepingBron
    from orders.services.herroeping import HerroepingGeweigerd, herroep_gelockte_order

    try:
        herroeping = herroep_gelockte_order(
            tenant,
            order,
            naam=order.customer.name or "",
            email=order.customer.email or "",
            regels=regels,
            hele_bestelling=False,
            toelichting=reden,
            bron=HerroepingBron.IETS_TERUGSTUREN,
        )
    except HerroepingGeweigerd as exc:
        raise RetourGeweigerd(str(exc)) from exc
    if herroeping.retour is None:  # vangnet: de koppeling is hierboven al getoetst
        raise RetourGeweigerd(gettext("Terugsturen via de webshop kan bij deze bestelling niet."))
    return herroeping.retour


def _gewone_retour(
    tenant: Tenant, order: Order, regels: Sequence[tuple[int, int]], reden: str, code: str
) -> Retour:
    """Retour zonder herroeping: met code van de bakker of buiten de bedenktijd."""
    from orders.services.retour_mail import plan_retourmail

    retourcode = _verbruik_code(tenant, order, code) if code else None
    retour = maak_retour(tenant, order, regels, reden=reden, retourcode=retourcode)
    if not retour.gratis:
        # Zodat de mail en de betaalknop meteen de labelprijs kennen (idempotent).
        from products.services.verzendproduct import ensure_verzendproduct

        ensure_verzendproduct(tenant, "retourlabel")
    plan_retourmail(retour, "retour_aangemeld")
    if retour.gratis:
        from integrations.services.retour_zending import plan_retourlabel

        plan_retourlabel(retour)
    return retour


def _log_retour_aangemeld(tenant: Tenant, order: Order, retour: Retour, aantal: int) -> None:
    log_activity(
        tenant=tenant,
        actor=None,
        action="retour_aangemeld",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        changes={"retour_id": retour.pk, "regels": aantal, "gratis": retour.gratis},
    )
