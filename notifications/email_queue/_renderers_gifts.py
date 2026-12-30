from __future__ import annotations

from typing import Any


def _render(
    tenant_id: int, context_ids: dict[str, Any], source: str, *, confirm: bool = False
) -> tuple[str, str, str, str]:
    from gifts.models import GiftDelivery
    from gifts.services.credentials import InvalidGiftCredential
    from gifts.services.forward_mail import FORWARD_KEY_PREFIX
    from gifts.services.mail_content import render_gift_confirm_mail, render_gift_mail
    from gifts.services.mail_dispatch import CONFIRM_KEY_PREFIX
    from notifications.exceptions import MailPermanent
    from notifications.services import _get_from_email

    delivery_id = context_ids.get("delivery_id")
    if type(delivery_id) is not int:
        raise MailPermanent("Onbekende cadeaumail.")
    deliveries = GiftDelivery.objects.filter(
        tenant_id=tenant_id,
        pk=delivery_id,
        grant__tenant_id=tenant_id,
        grant__source=source,
    ).exclude(delivery_key__startswith=FORWARD_KEY_PREFIX)
    # Bevestigmail en cadeaumail delen de tabel; de sleutel bepaalt welke het is.
    if confirm:
        deliveries = deliveries.filter(delivery_key__startswith=CONFIRM_KEY_PREFIX)
    else:
        deliveries = deliveries.exclude(delivery_key__startswith=CONFIRM_KEY_PREFIX)
    delivery = deliveries.select_related("tenant", "grant").first()
    if delivery is None:
        raise MailPermanent("Onbekende cadeaumail.")
    render = render_gift_confirm_mail if confirm else render_gift_mail
    try:
        content = render(delivery.tenant, delivery.grant_id)
    except InvalidGiftCredential:
        raise MailPermanent("Ongeldige of verlopen cadeaumail.") from None
    return content.subject, content.html, content.plain, _get_from_email(delivery.tenant)


def render_gift_signup(tenant_id: int, context_ids: dict[str, Any]) -> tuple[str, str, str, str]:
    return _render(tenant_id, context_ids, "signup")


def render_gift_signup_confirm(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Bevestigmail na aanmelden; de guard in tasks.py eist een pending aanmelding."""
    return _render(tenant_id, context_ids, "signup", confirm=True)


def render_gift_referral(tenant_id: int, context_ids: dict[str, Any]) -> tuple[str, str, str, str]:
    return _render(tenant_id, context_ids, "referral")


def render_gift_forward(tenant_id: int, context_ids: dict[str, Any]) -> tuple[str, str, str, str]:
    """Doorgeefmail twee dagen na het ophalen; de guard in tasks.py toetst vooraf."""
    from core.models import Tenant
    from gifts.services.credentials import InvalidGiftCredential
    from gifts.services.forward_mail import render_forward_mail
    from notifications.exceptions import MailPermanent
    from notifications.services import _get_from_email

    delivery_id = context_ids.get("delivery_id")
    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if type(delivery_id) is not int or tenant is None:
        raise MailPermanent("Onbekende doorgeefmail.")
    try:
        content = render_forward_mail(tenant, delivery_id)
    except InvalidGiftCredential:
        raise MailPermanent("Ongeldige of verlopen doorgeefmail.") from None
    return content.subject, content.html, content.plain, _get_from_email(tenant)
