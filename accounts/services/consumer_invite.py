"""Account-uitnodiging vanaf de bestel-bevestigingspagina (klantaccount).

Waarheids-contract: een anonieme bezoeker kan hiermee nooit een account
activeren of inloggen. De POST op de bevestigingspagina muteert niets en logt
niemand in; hij mailt hoogstens een ondertekende uitnodigingslink naar het
e-mailadres dat al aan de klant van die bestelling hangt. Pas wie die mailbox
opent (`shop_account_setup`) kiest een wachtwoord en krijgt het account.

Achtergrond: `docs/audit/REDTEAM_2026-08-19.md` R1. Voorheen zette de
bevestigingspagina direct een wachtwoord op het bestaande klantrecord en logde
in; met alleen het e-mailadres van een klant was dat een volledige overname.

De consume-kant staat in `accounts/views/shop_auth.py` (`shop_account_setup`).
"""

from __future__ import annotations

from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

from django.core import signing
from django.utils.translation import gettext_noop

from accounts.models import CustomerAccount
from core.logging import get_logger

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order

logger = get_logger(__name__)

INVITE_SALT = "consumer-account-invite"
INVITE_MAX_AGE = 24 * 60 * 60  # 24 uur - kort venster voor een uitnodiging
INVITE_SCOPE = "account-setup"


def make_consumer_invite_token(order: Order) -> str:
    """Ondertekend token voor de account-uitnodiging van deze bestelling.

    Draagt order-, klant- en tenant-id zodat de consume-kant alle drie opnieuw
    kan verifieren (fail-closed bij een token van een andere tenant).
    """
    return signing.dumps(
        {
            "scope": INVITE_SCOPE,
            "order": order.pk,
            "customer": order.customer_id,
            "tenant": order.tenant_id,
        },
        salt=INVITE_SALT,
    )


def load_consumer_invite_order(token: str, tenant: Tenant) -> Order | None:
    """Geef de order terug waar dit uitnodigingstoken bij hoort, of None.

    Fail-closed: None bij een ongeldige handtekening, een verlopen token, een
    verkeerde scope, een andere tenant, of als de order/klant-koppeling niet
    meer klopt. Muteert niets.
    """
    from orders.models import Order

    try:
        data: dict[str, Any] = signing.loads(token, max_age=INVITE_MAX_AGE, salt=INVITE_SALT)
    except (signing.BadSignature, signing.SignatureExpired):
        return None

    if data.get("scope") != INVITE_SCOPE:
        return None
    if data.get("tenant") != tenant.pk:
        return None

    order_id = data.get("order")
    if not isinstance(order_id, int):
        return None

    order = (
        Order.objects.filter(tenant=tenant, pk=order_id)
        .select_related("customer", "tenant")
        .first()
    )
    if order is None or order.customer_id != data.get("customer"):
        return None
    return order


def send_consumer_account_invite(order: Order, tenant: Tenant) -> bool:
    """Mail de uitnodiging (of een herstel-link) naar het adres van de klant.

    Waarheids-contract: stuurt hoogstens een mail naar `order.customer.email`,
    nooit naar een adres dat de bezoeker in dit verzoek meestuurt. Bestaat er al
    een account voor deze klant, dan gaat er een wachtwoord-herstel-link naar
    datzelfde adres in plaats van een uitnodiging. Raist nooit en zegt niets
    over het resultaat naar buiten: de view antwoordt altijd hetzelfde
    (anti-enumeratie).
    """
    from notifications.context import build_consumer_account_invite_context
    from notifications.email_queue.render_language import presentatietaal
    from notifications.services import send_email

    customer = order.customer
    email = (customer.email or "").strip()
    if not email:
        logger.info("consumer_invite_no_email", order_id=order.pk)
        return False

    account = CustomerAccount.objects.filter(customer=customer, tenant=tenant).first()
    if account is not None:
        from accounts.services import send_password_link

        return send_password_link(account, subject=gettext_noop("Wachtwoord herstellen"))

    invite_url = f"{tenant.get_shop_url()}/account/aanmaken/{make_consumer_invite_token(order)}/"
    # Context (onderwerp, preheader) in dezelfde taal als de mail (77T022).
    mailcontext = _invite_mail_context(order, tenant, email)
    taal = mailcontext.language if mailcontext is not None else None
    with presentatietaal(taal) if taal else nullcontext():
        context = build_consumer_account_invite_context(
            tenant=tenant,
            customer=customer,
            invite_url=invite_url,
            token_expiry_hours=INVITE_MAX_AGE // 3600,
        )
    return send_email(
        template_name="notifications/account_welcome.html",
        context=context,
        recipient_email=email,
        tenant=tenant,
        email_type="account_welcome",
        order_id=order.pk,
        communication_context=mailcontext,
    )


def _invite_mail_context(order: Order, tenant: Tenant, address: str) -> Any:
    """Mailcontext in de taal van deze bestelling (COMMIT_77C003).

    De klant bestelde net in die taal; elke uitnodiging is een eigen event, met een unieke
    ID zonder token of adres. `None` (uitrol uit of fout) laat de mail NL zoals vroeger.
    """
    from uuid import uuid4

    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=tenant,
        event_key=f"account-invite:{order.pk}:{uuid4().hex}",
        recipient=address,
        order=order,
        customer=order.customer,
    )


def consumer_welcome_redirect_url(order: Order) -> str:
    """Bestellingen-URL met de welkom-parameters (voorgestelde herinnerdag)."""
    from django.urls import reverse

    from accounts.services import DUTCH_DAYS

    suggested_day = (order.created_at.weekday() - 2) % 7
    return (
        reverse("shop-orders")
        + f"?welkom=1&dag={suggested_day}&dagnaam={DUTCH_DAYS[suggested_day]}"
    )
