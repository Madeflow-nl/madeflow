"""Provider-agnostische tenant-routing voor outbound email.

Borgt dat ELKE outbound email - direct via `services.send_email` of async via
`email_queue.send_email_task` - via het juiste tenant-verzenddomein gaat, zodat
DKIM/SPF aligned blijven en strikte ontvangers (SimpleLogin, Proton, zakelijke
spamfilters) de mail niet als phishing flaggen.

Per provider verschilt het mechanisme:
- **Mailgun**: routing via `msg.esp_extra={"sender_domain": ...}` (compat-tak;
  blijft tijdens dual-provider werken). Bron = `tenant.mailgun_domain`.
- **Postmark**: routeert op het geverifieerde From-domein, geen esp_extra. Het
  From-adres (afgeleid van `tenant.sender_domain`) bepaalt het domein.

Bug-historie: tot 2026-05-17 zat de routing alleen in `services.send_email`
(direct-send pad). De email-queue task vergat het, waardoor queue-mails via de
globale sender-domain gingen met phishing-flag. Bij een NIEUWE mail-send-route:
altijd deze helper aanroepen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from notifications.services.provider import active_provider

if TYPE_CHECKING:
    from django.core.mail import EmailMultiAlternatives

    from core.models import Tenant


def apply_routing(
    msg: EmailMultiAlternatives,
    tenant: Tenant | None,
    *,
    classification: str = "transactional",
    consent_id: int | None = None,
    gift_grant_id: int | None = None,
) -> None:
    """Pas provider-specifieke tenant-routing toe op ``msg``, vlak voor ``.send()``.

    Idempotent. Bij ``tenant is None`` of een leeg verzenddomein is dit een
    no-op (val terug op de globale default-domain - niet ideaal maar geen
    blocker). Voor Postmark gebeurt de routing via het From-adres (elders
    afgeleid); hier is er geen esp_extra te zetten.

    Args:
        msg: Anymail EmailMultiAlternatives, vlak voor ``.send()``.
        tenant: Tenant-context. ``None`` voor systeem-mails zonder tenant.
    """
    from notifications.exceptions import MailPermanent

    if classification == "broadcast":
        if tenant is None:
            raise MailPermanent("Broadcast vereist een bakkerij.")
        from notifications.services.broadcast import prepare_broadcast

        prepare_broadcast(msg, tenant, consent_id=consent_id, gift_grant_id=gift_grant_id)
        return
    if classification != "transactional":
        raise MailPermanent("Onbekende mailclassificatie.")
    if tenant is None:
        return

    if active_provider(tenant) == "mailgun":
        if tenant.mailgun_domain:
            msg.esp_extra = {"sender_domain": tenant.mailgun_domain}  # type: ignore[attr-defined]
    # Postmark: routing via het geverifieerde From-domein, geen esp_extra.
