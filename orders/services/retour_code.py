"""Gratis retourcode van de bakker (docs/features/retour.md, Gratis retourcode).

Bij een fout van de bakker: een eenmalige code, 30 dagen geldig, alleen voor deze
order. In de database staat alleen de digest. De leesbare code bestaat alleen in deze
functie en in de mail, die daarom direct verstuurd wordt (niet via de wachtrij: dan
zou de code in de taak-payload staan). Mislukt de mail, dan rolt alles terug.
Verbruiken gebeurt alleen in ``retour_aanmelden`` (COMMIT_25).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import Order, Retour, RetourCode, RetourStatus
from orders.services.retour_aanmelden import (
    RETOUR_ORDERSTATUSSEN,
    RetourGeweigerd,
    via_vervoerder_verstuurd,
)
from orders.services.retourcode import nieuwe_retourcode, retourcode_digest

logger = get_logger(__name__)

GELDIG_DAGEN = 30
_POGINGEN = 5


def _bewaar_code(order: Order, bericht: str, actor: Any) -> tuple[RetourCode, str]:
    for _poging in range(_POGINGEN):
        code = nieuwe_retourcode()
        try:
            with transaction.atomic():
                retourcode = RetourCode.objects.create(
                    tenant=order.tenant,
                    order=order,
                    code_digest=retourcode_digest(order.tenant, code) or "",
                    geldig_tot=timezone.now() + timedelta(days=GELDIG_DAGEN),
                    aangemaakt_door=actor if getattr(actor, "pk", None) else None,
                    bericht=bericht,
                )
            return retourcode, code
        except IntegrityError:
            continue  # zelfde digest bestaat al bij deze bakker: nieuwe code
    raise RetourGeweigerd("Een nieuwe code maken lukte niet. Probeer het nog eens.")


def _mail_code(order: Order, code: str, bericht: str) -> None:
    """Mail de code in de taal van de bestelling (76T002), zoals de andere directe ordermails.

    Zonder vastgelegde mailcontext (uitrol uit) NL; de taal van de bakker lekt nooit door.
    """
    from branding.models import BrandKit
    from notifications.context._brand import build_email_context
    from notifications.email_queue.render_language import LEGACY_LANGUAGE, presentatietaal
    from notifications.mail_routing import apply_routing
    from notifications.services import _get_from_email, html_to_plain_text
    from notifications.services.communication_context import directe_ordermailcontext
    from notifications.services.provider import connection_for

    tenant = order.tenant
    mailcontext = directe_ordermailcontext(order, "retour_code", order.customer.email)
    taal = str(mailcontext.language) if mailcontext is not None else LEGACY_LANGUAGE
    with presentatietaal(taal):
        context = build_email_context(order, tenant, BrandKit.load(tenant))
        status_url = context.get("status_url", "")
        context.update(
            {
                "subject": gettext("Gratis retour voor bestelling #%(nummer)s")
                % {"nummer": order.order_number},
                "order_number": order.order_number or "",
                "code": code,
                "bericht": bericht,
                "geldig_dagen": GELDIG_DAGEN,
                # Fragment, geen querystring: de code komt zo niet in server- of proxylogs.
                "cta_url": f"{status_url}#retourcode={code}" if status_url else "",
                "cta_text": gettext("Retour aanmelden"),
            }
        )
        html_body = render_to_string("emails/retour_code.html", context)
    msg = EmailMultiAlternatives(
        subject=context["subject"],
        body=html_to_plain_text(html_body),
        from_email=_get_from_email(tenant),
        to=[order.customer.email],
    )
    msg.attach_alternative(html_body, "text/html")
    apply_routing(msg, tenant)
    msg.connection = connection_for(tenant)
    msg.send()


def maak_retourcode(order: Order, bericht: str, actor: Any, request: Any = None) -> str:
    """Maak een gratis retourcode, mail hem, en geef de leesbare code terug (alleen voor de melding)."""
    if order.status not in RETOUR_ORDERSTATUSSEN or not order.shipping_method:
        raise RetourGeweigerd("Een gratis retour kan pas als de bestelling verzonden is.")
    if not via_vervoerder_verstuurd(order):
        raise RetourGeweigerd(
            "Deze bestelling ging niet via de verzendkoppeling, dus een retourlabel kan niet. "
            "Spreek een retour met de klant zelf af."
        )
    if not order.customer.email:
        raise RetourGeweigerd(
            "De klant heeft geen e-mailadres, dus de code kan niet verstuurd worden."
        )
    with transaction.atomic():
        # Een nieuwe code maakt de vorige, nog ongebruikte, ongeldig.
        RetourCode.objects.for_tenant(order.tenant).filter(
            order=order, gebruikt_op__isnull=True, geldig_tot__gt=timezone.now()
        ).update(geldig_tot=timezone.now())
        retourcode, code = _bewaar_code(order, bericht, actor)
        try:
            _mail_code(order, code, bericht)
        except Exception as exc:
            logger.exception("retourcode_mail_mislukt", extra={"order_id": order.pk})
            raise RetourGeweigerd(
                "De mail met de code kon niet verstuurd worden. Probeer het nog eens."
            ) from exc
        log_activity(
            tenant=order.tenant,
            actor=actor,
            action="webshop_retourcode_verstuurd",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"retourcode_id": retourcode.pk},
            request=request,
        )
    return code


def maak_retour_gratis(retour: Retour, actor: Any, request: Any = None) -> None:
    """Maak een lopende, nog niet betaalde retour gratis en laat het label meteen maken.

    Voor een retour die al loopt (bijvoorbeeld na een herroeping): een code kan dan niet meer,
    want de producten zitten al in deze retour (besluit 8 okt, 1a). Zelfde uitkomst als
    aanmelden met een code: status betaald, ``gratis``, label via ``plan_retourlabel``.
    """
    from integrations.services.retour_zending import plan_retourlabel

    with transaction.atomic():
        vers = Retour.objects.for_tenant(retour.tenant).select_for_update().get(pk=retour.pk)
        if vers.status != RetourStatus.AANGEMELD or vers.gratis:
            raise RetourGeweigerd("Deze retour is al betaald of gratis.")
        vers.gratis = True
        vers.status = RetourStatus.BETAALD
        vers.save(update_fields=["gratis", "status"])
        log_activity(
            tenant=vers.tenant,
            actor=actor,
            action="retour_gratis_gemaakt",
            target_type="order",
            target_id=vers.order_id,
            target_label=vers.order.order_number or "",
            changes={"retour_id": vers.pk},
            request=request,
        )
        plan_retourlabel(vers)
