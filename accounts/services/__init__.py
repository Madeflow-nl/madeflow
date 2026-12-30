from __future__ import annotations

from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.db import models, transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext, gettext_noop

from accounts.models import INVOICE_FREQUENCY_CHOICES, CustomerAccount
from core.logging import get_logger
from notifications.context import (
    build_account_welcome_context,
    build_order_on_account_context,
    build_order_reminder_context,
    build_payment_received_context,
)
from notifications.services import send_email

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer
    from orders.models import Order

logger = get_logger(__name__)


def send_password_link(
    account: CustomerAccount, subject: str = gettext_noop("Wachtwoord instellen")
) -> bool:
    """Stuurt mail met wachtwoord-instel link. Aanroepen NA DB-commit.

    `subject` is een NL-msgid (`gettext_noop`), eventueel met `%(naam)s` voor de bakkerij;
    het onderwerp komt in dezelfde taal als de mail (77T016). Vrije tekst blijft letterlijk.
    """
    from notifications.email_queue.render_language import presentatietaal

    user = account.user
    email = user.email or account.customer.email

    if not email:
        logger.warning(f"Cannot send password link for account {account.pk}: no email address")
        return False

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    password_set_url = (
        f"{account.tenant.get_shop_url()}/account/wachtwoord-instellen/{uid}/{token}/"
    )

    mailcontext = account_mail_context(account, "account-password-link", email)
    taal = mailcontext.language if mailcontext is not None else None
    with presentatietaal(taal) if taal else nullcontext():
        context = build_account_welcome_context(account, password_set_url)  # 77T022
        onderwerp = gettext(subject)
    if "%(naam)s" in onderwerp:
        onderwerp = onderwerp % {"naam": account.tenant.name}
    context["subject"] = onderwerp

    return send_email(
        template_name="notifications/account_welcome.html",
        context=context,
        recipient_email=email,
        tenant=account.tenant,
        email_type="account_welcome",
        communication_context=mailcontext,
    )


def account_mail_context(account: CustomerAccount, soort: str, recipient: str) -> Any:
    """Vaste mailcontext in de taal van de klant voor een directe accountmail (COMMIT_77).

    Elke aanvraag is een eigen event (geen retry), dus een unieke event-ID zonder token.
    Lukt vastleggen niet, of staat de uitrol nog uit bij een niet-NL-taal, dan `None` en
    gaat de mail zoals vroeger.
    """
    from uuid import uuid4

    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=account.tenant,
        event_key=f"{soort}:{account.pk}:{uuid4().hex}",
        recipient=recipient,
        customer=account.customer,
    )


def send_account_welcome_email(
    account: CustomerAccount, password_set_url: str | None = None
) -> bool:
    """Stuurt welkomstmail met wachtwoord-instel link. Aanroepen NA DB-commit."""
    if password_set_url:
        # Legacy pad: URL al gegenereerd door caller
        user = account.user
        email = user.email or account.customer.email

        if not email:
            logger.warning(f"Cannot send welcome email for account {account.pk}: no email address")
            return False

        from notifications.email_queue.render_language import presentatietaal

        # In de taal van de klant, niet van het request (COMMIT_77C001); context mee (77T022).
        mailcontext = account_mail_context(account, "account-welcome", email)
        taal = mailcontext.language if mailcontext is not None else None
        with presentatietaal(taal) if taal else nullcontext():
            context = build_account_welcome_context(account, password_set_url)

        return send_email(
            template_name="notifications/account_welcome.html",
            context=context,
            recipient_email=email,
            tenant=account.tenant,
            email_type="account_welcome",
            communication_context=mailcontext,
        )

    return send_password_link(account, subject=gettext_noop("Welkom bij %(naam)s"))


def send_order_confirmation_on_account(order: Order) -> bool:
    """Stuurt bestelbevestiging voor op-rekening bestellingen."""
    if not order.customer_id or not order.customer.email:
        logger.warning(
            f"Cannot send on-account confirmation for order {order.order_number}: no customer email"
        )
        return False

    context = build_order_on_account_context(order)

    return send_email(
        template_name="notifications/order_confirmation_on_account.html",
        context=context,
        recipient_email=order.customer.email,
        tenant=order.tenant,
        order=order,
        email_type="order_confirmation_on_account",
        order_id=order.pk,
    )


def send_payment_received_on_account(order: Order) -> bool:
    """Stuurt betaalbevestiging voor op-rekening bestellingen."""
    if not order.customer_id or not order.customer.email:
        logger.warning(
            f"Cannot send payment received for order {order.order_number}: no customer email"
        )
        return False

    from notifications.services.communication_context import (
        directe_ordermailcontext,
        in_contexttaal,
    )

    # Directe route in de taal van de order (74C001); `None` houdt de mail NL.
    email_type = "payment_received_on_account"
    mailcontext = directe_ordermailcontext(order, email_type, order.customer.email)
    with in_contexttaal(mailcontext):
        context = build_payment_received_context(order)

    return send_email(
        template_name="notifications/payment_received_on_account.html",
        context=context,
        recipient_email=order.customer.email,
        tenant=order.tenant,
        order=order,
        email_type=email_type,
        order_id=order.pk,
        communication_context=mailcontext,
    )


def _get_featured_products(tenant: Tenant, limit: int = 3) -> list[dict[str, str]]:
    """Haal featured/nieuwe producten op voor reminder emails."""
    from decimal import Decimal

    from notifications.context._helpers import _format_price
    from pricing.services import resolve_price
    from products.models import PriceCategory, Product

    default_cat = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()

    products = (
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_archived=False)
        .filter(models.Q(is_featured=True) | models.Q(is_new_until__gte=timezone.localdate()))
        .select_related("vat_category")
        .order_by("-is_featured", "-is_new_until")[:limit]
    )

    shop_url = tenant.get_shop_url()
    result = []
    for p in products:
        item: dict[str, str] = {"name": p.name, "url": f"{shop_url}/producten/"}
        if p.image:
            item["image_url"] = f"{shop_url}{p.image.url}"
        price = resolve_price(p, default_cat) if default_cat else None
        if price is not None:
            vat_rate = p.vat_category.rate if p.vat_category else Decimal("0")
            price_incl = (price * (1 + vat_rate)).quantize(Decimal("0.01"))
            # Notatie van de mailtaal ("12,50", EN "12.50"); was altijd met punt (76T018).
            item["price"] = _format_price(price_incl)
        result.append(item)
    return result


#: Dag voluit per mailtaal; DE met komma en punt. NL "maandag 3 maart" zoals altijd (77T017).
_DAG_FORMAAT = {"de": "l, j. F"}


def _get_next_available_date(tenant: Tenant) -> str:
    """Eerstvolgende beschikbare besteldatum in de presentatietaal van de mail (buiten: NL)."""
    from django.utils.translation import override as translation_override

    from announcements.services import blocked_dates_for
    from notifications.email_queue.render_language import huidige_presentatietaal
    from orders.services.available_dates import get_available_dates

    blocked = blocked_dates_for(tenant)
    dates = get_available_dates(
        cutoff_time=tenant.cutoff_time,
        order_cutoff_days=tenant.order_cutoff_days,
        blocked_dates=set(blocked),
    )
    if not dates:
        return ""
    taal = huidige_presentatietaal()
    with translation_override(taal):
        from django.utils.formats import date_format

        return date_format(dates[0], _DAG_FORMAAT.get(taal, "l j F"))


def send_order_reminder(account: CustomerAccount) -> bool:
    """Stuurt bestelherinnering naar klant."""
    from accounts.views import make_shop_auto_login_token

    email = account.user.email or account.customer.email

    if not email:
        logger.warning(f"Cannot send order reminder for account {account.pk}: no email address")
        return False

    from notifications.email_queue.render_language import presentatietaal

    token = make_shop_auto_login_token(account.user_id)
    shop_url = account.tenant.get_shop_url()
    auto_login_url = f"{shop_url}/account/auto-login/{token}/"
    # In de taal van de klant (77T017); zonder context (uitrol uit) NL zoals vroeger.
    mailcontext = account_mail_context(account, "order-reminder", email)
    taal = mailcontext.language if mailcontext is not None else None
    with presentatietaal(taal) if taal else nullcontext():
        featured = _get_featured_products(account.tenant)
        next_date = _get_next_available_date(account.tenant)
        context = build_order_reminder_context(
            account, featured_products=featured, next_date=next_date, shop_url=auto_login_url
        )

    return send_email(
        template_name="notifications/order_reminder.html",
        context=context,
        recipient_email=email,
        tenant=account.tenant,
        email_type="order_reminder",
        communication_context=mailcontext,
    )


@transaction.atomic
def create_consumer_account(
    customer: Customer,
    password: str,
    tenant: Tenant,
) -> CustomerAccount:
    """Create a User + CustomerAccount for a consumer (retail) customer.

    Raises ValueError when the email is already taken or an account
    already exists for this customer + tenant.
    """
    email = customer.email
    if not email:
        raise ValueError(gettext("Klant heeft geen e-mailadres."))

    if User.objects.filter(username=email).exists():
        raise ValueError(gettext("Er bestaat al een account met dit e-mailadres."))

    if CustomerAccount.objects.filter(customer=customer, tenant=tenant).exists():
        raise ValueError(gettext("Deze klant heeft al een account."))

    # Zet voornaam op User zodat de header een korte naam kan tonen
    first_name = (customer.name or "").split()[0] if customer.name else ""
    user = User.objects.create_user(
        username=email,
        email=email,
        password=password,
        first_name=first_name,
    )
    invoice_frequency = (
        "manual"
        if hasattr(customer, "price_category")
        and customer.price_category
        and customer.price_category.slug == "retail"
        else "monthly"
    )
    return CustomerAccount.objects.create(
        user=user, customer=customer, tenant=tenant, invoice_frequency=invoice_frequency
    )


DUTCH_DAYS = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]


def send_consumer_welcome_email(account: CustomerAccount, order: Order) -> bool:
    """Send consumer welcome email with reminder opt-in.

    Idempotent: skips if consumer_welcome_sent_at is already set.
    Never raises — email failure must not break account creation.
    """
    from django.utils import timezone

    from notifications.context import build_consumer_welcome_context
    from notifications.email_queue.render_language import presentatietaal

    if account.consumer_welcome_sent_at is not None:
        return False

    email = account.user.email or account.customer.email
    if not email:
        logger.warning("consumer_welcome_no_email", account_id=account.pk)
        return False

    try:
        shop_url = account.tenant.get_shop_url()
        token = account.reminder_unsubscribe_token
        day_labels = ["Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo"]
        reminder_days = [
            {
                "label": day_labels[i],
                "url": f"{shop_url}/account/herinnering/activeer/{token}/?dag={i}",
            }
            for i in range(7)
        ]
        orders_url = f"{shop_url}/account/bestellingen/"
        forgot_pw_url = f"{shop_url}/account/wachtwoord-vergeten/"

        # Zelfde event als de queue-route (welkom gaat eenmaal); taal van de klant. De
        # context (onderwerp, voordelen, dagknoppen) in dezelfde taal als de mail (77T020).
        mailcontext = _welcome_context(account, email)
        taal = mailcontext.language if mailcontext is not None else None
        with presentatietaal(taal) if taal else nullcontext():
            context = build_consumer_welcome_context(
                account=account,
                reminder_days=reminder_days,
                orders_url=orders_url,
                forgot_pw_url=forgot_pw_url,
            )

        sent = send_email(
            template_name="notifications/account_welcome_consumer.html",
            context=context,
            recipient_email=email,
            tenant=account.tenant,
            email_type="consumer_welcome",
            communication_context=mailcontext,
        )

        if sent:
            account.consumer_welcome_sent_at = timezone.now()
            account.save(update_fields=["consumer_welcome_sent_at"])

        return sent
    except Exception:
        logger.exception("consumer_welcome_email_failed", account_id=account.pk)
        return False


def _welcome_context(account: CustomerAccount, email: str) -> Any:
    """Vaste mailcontext voor de eenmalige klantwelkomst (COMMIT_77C001).

    Eén event per account (`welcome-consumer:<id>`, dezelfde sleutel als de queue), zodat een
    herhaalde poging dezelfde taal krijgt. `None` bij uitrol uit of fout: dan NL zoals vroeger.
    """
    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=account.tenant,
        event_key=f"welcome-consumer:{account.pk}",
        recipient=email,
        customer=account.customer,
    )


def enqueue_consumer_welcome(account: CustomerAccount) -> None:
    """Zet de klant-welkom-mail in de email-queue (garantie + dead-letter).

    Idempotent: skipt als ``consumer_welcome_sent_at`` al staat. Zet sent_at zodra
    de mail is aangenomen (de queue garandeert de aflevering). Nooit raisen -
    mailfout mag account-aanmaak niet breken. De directe ``send_consumer_welcome_email``
    blijft bestaan als fallback.
    """
    from django.db import transaction
    from django.utils import timezone

    from notifications.email_queue.enqueue import enqueue

    # audit: geen gebruikersactie - automatische welkom-enqueue (de account-aanmaak
    # zelf is de gelogde gebruikersactie; dit is het mail-side-effect).
    if account.consumer_welcome_sent_at is not None:
        return
    email = account.user.email or account.customer.email
    if not email:
        logger.warning("consumer_welcome_no_email", account_id=account.pk)
        return

    account.consumer_welcome_sent_at = timezone.now()
    account.save(update_fields=["consumer_welcome_sent_at"])

    tenant_id = account.tenant_id
    account_id = account.pk

    def _enqueue() -> None:
        # Na de commit: zelfde event en taal als de directe route (COMMIT_77C002).
        enqueue(
            tenant_id=tenant_id,
            mail_type="consumer_welcome",
            recipient=email,
            context_ids={"account_id": account_id},
            idempotency_key=f"welcome-consumer:{account_id}",
            communication_context=_welcome_context(account, email),
        )

    transaction.on_commit(_enqueue)


def get_invoice_frequency_summary(tenant: Tenant) -> tuple[list[dict[str, Any]], int]:
    """Return (frequency_summary, frequency_total) for the facturatie settings tab."""
    freq_display = dict(INVOICE_FREQUENCY_CHOICES)
    freq_counts = (
        CustomerAccount.objects.filter(tenant=tenant, is_active=True)
        .values("invoice_frequency")
        .annotate(count=Count("id"))
        .order_by("invoice_frequency")
    )
    summary: list[dict[str, Any]] = []
    total = 0
    for row in freq_counts:
        summary.append(
            {
                "label": freq_display.get(row["invoice_frequency"], row["invoice_frequency"]),
                "count": row["count"],
            }
        )
        total += row["count"]
    return summary, total
