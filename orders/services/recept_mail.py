"""Recept-mails: per digitale orderregel één mail met de pdf als bijlage.

Bij een bestelling met alleen recepten na het plaatsen (``rond_digitaal_af``), bij
een gemengde bestelling zodra hij verwerkt wordt (betaald of direct, de
processing-side-effect in ``OrderStatusService``). ``ReceptMail`` legt elke mail
vast: per regel maar één van soort ``bestelling`` (database-constraint), dus een
herhaalde webhook of retry mailt niet dubbel. Zie docs/features/digitale-download.md.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db import IntegrityError, transaction

from core.logging import get_logger
from core.models import Tenant
from core.services.activity_log import log_activity
from customers.models import Customer
from orders.models import Order, OrderCreatedVia, OrderLine, ReceptMail, ReceptMailSoort

logger = get_logger(__name__)

MAIL_TYPE = "recept_download"

# Pas na verwerking mag het recept de deur uit; een onbetaalde of geannuleerde
# gemengde bestelling krijgt niets.
_MAILBARE_STATUSSEN = frozenset({"processing", "ready_pickup", "ready_shipping", "completed"})


def _digitale_regels(order: Order) -> list[OrderLine]:
    regels = order.lines.select_related("product").filter(
        product__is_digitaal=True, product__tenant=order.tenant
    )
    if order.split_parent_id is not None:
        # Gesplitst: de regels zijn kopieën; wat de oorspronkelijke order al mailde
        # gaat niet nog een keer.
        al_gemaild = ReceptMail.objects.for_tenant(order.tenant).filter(
            order_line__order_id=order.split_parent_id, soort=ReceptMailSoort.BESTELLING
        )
        regels = regels.exclude(product_id__in=al_gemaild.values("order_line__product_id"))
    return list(regels)


def _zet_in_de_queue(regel: OrderLine, email: str, soort: str, sleutel: str) -> None:
    from notifications.email_queue.enqueue import enqueue

    tenant_id = regel.order.tenant_id
    regel_id = regel.pk

    def _stuur() -> None:
        # Een mislukte queue mag de bestelling nooit blokkeren; de mail is te herstellen
        # met "Mail opnieuw", een vastgelopen order niet.
        try:
            enqueue(
                tenant_id=tenant_id,
                mail_type=MAIL_TYPE,
                recipient=email,
                context_ids={"order_line_id": regel_id},
                idempotency_key=sleutel,
            )
        except Exception:
            logger.exception("recept_mail_queue_mislukt", regel_id=regel_id, soort=soort)

    transaction.on_commit(_stuur)


def verstuur_recept_mails(order: Order) -> int:
    """Zet per digitale regel van deze order één recept-mail klaar; geeft het aantal nieuwe.

    Contract: no-op (0) voor een demo-tenant, een order zonder digitale regels, een
    order die (nog) niet verwerkt is, een levering van een vaste bestelling, of een
    klant zonder e-mailadres. Een gesplitste order mailt alleen wat de oorspronkelijke
    order nog niet mailde; de oorspronkelijke order zelf mailt na het splitsen niets meer. Een regel
    waarvan het recept geen pdf meer heeft wordt overgeslagen en gelogd; de order
    zelf blijft geldig. Idempotent per regel.
    """
    # audit: geen gebruikersactie - systeemmail na de bestelling; log_activity per mail hieronder
    if order.tenant.is_demo or order.status not in _MAILBARE_STATUSSEN:
        return 0
    if order.created_via == OrderCreatedVia.RECURRING_CRON:
        return 0  # een vaste bestelling mailt niet elke levering hetzelfde recept
    if order.is_split_parent:
        return 0  # gesplitst: de kinderen mailen (docs/reference/ORDER_SPLIT_INVARIANTS.md)
    email = (order.customer.email or "").strip() if order.customer else ""
    if not email:
        return 0
    nieuw = 0
    for regel in _digitale_regels(order):
        if not regel.product or not regel.product.download_bestand:
            logger.warning("recept_mail_geen_pdf", order_id=order.pk, regel_id=regel.pk)
            continue
        try:
            with transaction.atomic():
                ReceptMail.objects.create(
                    tenant=order.tenant,
                    order_line=regel,
                    email=email,
                    soort=ReceptMailSoort.BESTELLING,
                )
        except IntegrityError:
            continue  # deze regel is al gemaild
        _zet_in_de_queue(regel, email, ReceptMailSoort.BESTELLING, f"recept-{regel.pk}")
        log_activity(
            tenant=order.tenant,
            actor=None,
            action="recept_gemaild",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"recept": regel.product.name},
        )
        nieuw += 1
    return nieuw


OPNIEUW_VERSTUURD = "{naam} is opnieuw gemaild naar {email}."
OPNIEUW_NIET_BESCHIKBAAR = "Dit recept is niet meer beschikbaar."


def zet_recepten_op_de_kaarten(kaarten: Sequence[Any], tenant: Tenant) -> None:
    """Vul ``recept_regels`` op de bestelkaarten van Mijn bestellingen, in één query.

    Alleen regels waarvan het recept nog actief is en een pdf heeft: anders geen knop.
    """
    # audit: geen gebruikersactie - leeswerk voor de lijst
    per_order = {kaart.order.pk: kaart for kaart in kaarten}
    if not per_order:
        return
    regels = (
        OrderLine.objects.filter(
            order_id__in=per_order,
            order__tenant=tenant,
            order__status__in=_MAILBARE_STATUSSEN,
            product__is_digitaal=True,
            product__is_active=True,
        )
        .exclude(product__download_bestand="")
        .select_related("product")
        .order_by("pk")
    )
    for regel in regels:
        per_order[regel.order_id].recept_regels.append(regel)


def mail_recept_opnieuw(
    *,
    tenant: Tenant,
    customer: Customer,
    regel_id: int,
    actor: AbstractBaseUser | AnonymousUser | None,
) -> tuple[bool, str]:
    """Stuur één recept opnieuw naar de klant ("Mail opnieuw" in Mijn bestellingen).

    Contract: alleen een digitale regel van een verwerkte bestelling van deze klant
    binnen deze tenant, met een actief recept met pdf; anders ``(False, melding)``
    zonder iets te sturen (fail-closed). Telt mee in de daggrens per adres.
    """
    from orders.services.digitaal import DAGGRENS_MELDING, digitaal_daggrensfout

    regel = (
        OrderLine.objects.filter(
            pk=regel_id,
            order__tenant=tenant,
            order__customer=customer,
            order__status__in=_MAILBARE_STATUSSEN,
            product__is_digitaal=True,
            product__is_active=True,
        )
        .select_related("product", "order")
        .first()
    )
    if regel is None or regel.product is None or not regel.product.download_bestand:
        return False, OPNIEUW_NIET_BESCHIKBAAR
    email = (customer.email or "").strip()
    if not email:
        return False, OPNIEUW_NIET_BESCHIKBAAR
    if digitaal_daggrensfout(tenant, email) is not None:
        return False, DAGGRENS_MELDING
    mail = ReceptMail.objects.create(
        tenant=tenant, order_line=regel, email=email, soort=ReceptMailSoort.OPNIEUW
    )
    _zet_in_de_queue(regel, email, ReceptMailSoort.OPNIEUW, f"recept-{regel.pk}-opnieuw-{mail.pk}")
    log_activity(
        tenant=tenant,
        actor=actor,
        action="recept_opnieuw_gemaild",
        target_type="order",
        target_id=regel.order_id,
        target_label=regel.order.order_number or "",
        changes={"recept": regel.product.name},
    )
    return True, OPNIEUW_VERSTUURD.format(naam=regel.product.name, email=email)
