"""Renderers per mail-type voor de email-queue.

Elke renderer voldoet aan `MailRenderer = Callable[[int, dict[str, int]],
RenderResult]` (subject, html, plain, from_email), optioneel met een vijfde
element: een `EmailAttachment` (factuurmail) of None.

Renderers doen zelf de DB-lookup op basis van `context_ids`. Als de
verwachte data ontbreekt (bv. order verwijderd) wordt `MailgunPermanent`
geraised - geen retry, want de situatie verandert niet.

Imports staan in de renderer-body om boot-time circular imports te
voorkomen (Celery autodiscover laadt deze module vroeg in de boot).
"""

from __future__ import annotations

from typing import Any

from notifications.email_queue._renderers_invoice import (
    render_invoice_reminder as render_invoice_reminder,
)
from notifications.email_queue._renderers_invoice import (
    render_invoice_send as render_invoice_send,
)


def render_ready_for_pickup(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de 'klaar voor afhalen'-mail voor één order."""
    from django.template.loader import render_to_string

    from notifications.context.order_lifecycle import build_ready_for_pickup_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("ready_for_pickup renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"ready_for_pickup: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"ready_for_pickup: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_ready_for_pickup_context(order)
    subject = str(context.get("subject", "Je bestelling ligt klaar!"))
    html_body = render_to_string("emails/ready_for_pickup.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_order_confirmation(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de orderbevestiging (klant) voor één order.

    Template-keuze volgt `send_order_confirmation`: delivery -> delivery-template,
    anders de pickup-template. De zakelijke on-account-bevestiging is een eigen
    type/renderer (C7a-bis), niet hier.
    """
    from django.template.loader import render_to_string

    from notifications.context.order_lifecycle import (
        bevestiging_template,
        build_order_confirmation_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("order_confirmation renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"order_confirmation: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_confirmation: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    template = bevestiging_template(order)

    context = build_order_confirmation_context(order)
    context.update(_guest_activation_block(order))
    subject = str(context.get("subject", "Je bestelling is gelukt!"))
    html_body = render_to_string(template, context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def _guest_activation_block(order: Any) -> dict[str, Any]:
    """Activatieblok voor een gast met vaste bestelling; nog niet klaar = retry."""
    from notifications.context.guest_activation import ActivationNotReady, build_activation_block
    from notifications.exceptions import MailTransient

    try:
        return build_activation_block(order)
    except ActivationNotReady as exc:
        raise MailTransient(str(exc)) from exc


def render_order_payment_request(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de betaalverzoek-mail: bestelbevestiging + "Betaal nu"-knop.

    Hergebruikt het bevestigingstemplate (pickup/delivery) en -context, maar met
    een betaalverzoek-onderwerp en drie extra context-keys:

    - ``show_payment_button``: knop tonen? Alleen als er een ``payment_link_url``
      is EN de order nog niet betaald (een al-betaalde order krijgt geen
      "Betaal nu").
    - ``payment_cta_text``: knop-label incl. bedrag ("Betaal nu € 11,25").
    - ``settle_after_payment``: toont het "let op, pas vast na betaling"-kader.
      Leest de tenant-instelling (COMMIT_5 vult het veld in; tot dan default
      False -> kader verborgen).

    Eigen mail_type/idempotency-key, los van ``order_confirmation`` zodat de
    betaalverzoek-mail (bij order-create) niet dedupet tegen de bevestiging na
    betaling.
    """
    from django.template.loader import render_to_string

    from notifications.context.order_lifecycle import (
        betaalverzoek_teksten,
        bevestiging_template,
        build_order_confirmation_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("order_payment_request renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"order_payment_request: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_payment_request: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    template = bevestiging_template(order)

    context = build_order_confirmation_context(order)
    context["recurring_offer_show"] = False
    subject, knop = betaalverzoek_teksten(order, str(context.get("total", "")))
    context.update(
        {
            "show_payment_button": bool(order.payment_link_url) and not order.is_paid,
            "payment_link_url": order.payment_link_url,
            "payment_cta_text": knop,
            "settle_after_payment": getattr(
                order.tenant, "require_payment_before_processing", False
            ),
        }
    )
    html_body = render_to_string(template, context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_order_confirmation_on_account(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de zakelijke (on-account) orderbevestiging voor één order.

    Eigen type/template los van de standaard-bevestiging: de zakelijke variant
    legt de verzamelfactuur uit (`build_order_on_account_context`).
    """
    from django.template.loader import render_to_string

    from notifications.context.order_invoice import build_order_on_account_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent(
            "order_confirmation_on_account renderer needs context_ids['order_id']"
        )

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(
            f"order_confirmation_on_account: order {order_id} not found"
        ) from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_confirmation_on_account: tenant mismatch "
            f"(expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_order_on_account_context(order)
    subject = str(context.get("subject", "Je bestelling is gelukt!"))
    html_body = render_to_string("notifications/order_confirmation_on_account.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_payment_failed(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
    """Render de 'betaling mislukt'-mail (klant) met retry-link voor één order.

    De retry-link komt uit `build_order_pay_url()`: een absolute URL op de
    shop-host van de tenant. Hier stond eerst een kale `reverse()`, en een
    relatief pad in een mailclient gaat nergens heen.
    """
    from django.template.loader import render_to_string

    from notifications.context.order_lifecycle import build_payment_failed_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order
    from orders.services.order_pay_page import build_order_pay_url

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("payment_failed renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"payment_failed: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"payment_failed: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_payment_failed_context(order, retry_url=build_order_pay_url(order))
    subject = str(context.get("subject", "Je betaling is niet gelukt"))
    html_body = render_to_string("emails/payment_failed.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_order_shipped(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
    """Render de 'bestelling onderweg'-mail (klant) voor één order."""
    from django.template.loader import render_to_string

    from notifications.context.order_lifecycle import build_order_shipped_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("order_shipped renderer needs context_ids['order_id']")

    try:
        order = (
            # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
            Order.objects.select_related("tenant", "customer", "pickup_location")
            .prefetch_related("lines__product")
            .get(pk=order_id)
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"order_shipped: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_shipped: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_order_shipped_context(order)
    subject = str(context.get("subject", "Je bestelling is onderweg!"))
    html_body = render_to_string("emails/order_shipped.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_order_cancelled(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de 'bestelling geannuleerd'-mail (klant) voor één order."""
    from django.template.loader import render_to_string

    from notifications.context.order_changes import build_order_cancelled_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("order_cancelled renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"order_cancelled: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_cancelled: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_order_cancelled_context(order)
    subject = str(context.get("subject", "Je bestelling is geannuleerd"))
    html_body = render_to_string("emails/order_cancelled.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_new_order_bakery(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de 'nieuwe bestelling'-melding voor de bakker (tenant-mailbox).

    Geen klantmail: de ontvanger is de bakkerij zelf; de enqueue-helper bepaalt
    het adres + de notification_preference, de renderer doet alleen de inhoud.
    """
    from django.template.loader import render_to_string

    from notifications.context.order_lifecycle import build_new_order_bakery_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("bakery_new_order renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"bakery_new_order: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"bakery_new_order: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_new_order_bakery_context(order)
    subject = str(context.get("subject", f"Nieuwe bestelling: {order.order_number}"))
    html_body = render_to_string("emails/baker_new_order.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_receipt(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
    """Render de kassa-bon (inline-HTML, geen PDF) voor één order."""
    from django.template.loader import render_to_string

    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order
    from orders.services.receipt import build_receipt_mail_context

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("kassa_receipt renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant").get(pk=order_id)
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"kassa_receipt: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"kassa_receipt: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_receipt_mail_context(order)
    subject = str(context.get("subject", "Bon"))
    html_body = render_to_string("kassa/receipt_email.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_consumer_welcome(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de klant-welkom-mail (na eerste bestelling + account) voor één account.

    De reminder-/account-links worden hier uit het account herbouwd (mirror van
    `send_consumer_welcome_email`); de unsubscribe-token is een opgeslagen veld,
    dus render-tijd is veilig.
    """
    from django.template.loader import render_to_string

    from accounts.models import CustomerAccount
    from notifications.context import build_consumer_welcome_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text

    account_id = context_ids.get("account_id")
    if account_id is None:
        raise MailgunPermanent("consumer_welcome renderer needs context_ids['account_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        account = CustomerAccount.objects.select_related("tenant", "user", "customer").get(
            pk=account_id
        )
    except CustomerAccount.DoesNotExist as exc:
        raise MailgunPermanent(f"consumer_welcome: account {account_id} not found") from exc

    if account.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"consumer_welcome: tenant mismatch (expected {tenant_id}, got {account.tenant_id})"
        )

    shop_url = account.tenant.get_shop_url()
    token = account.reminder_unsubscribe_token
    day_labels = ["Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo"]
    reminder_days = [
        {"label": day_labels[i], "url": f"{shop_url}/account/herinnering/activeer/{token}/?dag={i}"}
        for i in range(7)
    ]
    context = build_consumer_welcome_context(
        account=account,
        reminder_days=reminder_days,
        orders_url=f"{shop_url}/account/bestellingen/",
        forgot_pw_url=f"{shop_url}/account/wachtwoord-vergeten/",
    )
    subject = str(context.get("subject", "Welkom!"))
    html_body = render_to_string("notifications/account_welcome_consumer.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(account.tenant)

    return subject, html_body, plain_body, from_email


def render_order_reminder(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
    """Render de klant-bestelherinnering voor één account (retry-pad).

    Mirror van het directe pad ``send_order_reminder`` (``accounts/services``):
    de dagelijkse cron blijft dat pad gebruiken; alleen de bounce-retry-sweep
    rendert via deze functie. Hangt aan ``account_id`` (niet aan een order):
    featured products, eerstvolgende besteldatum en het auto-login-token worden
    vers per render opgebouwd, zodat een retry een paar uur later juist actuele
    waarden en een vers 48u-token meekrijgt (anders dan ``consumer_welcome``,
    dat een opgeslagen token gebruikt).
    """
    from django.template.loader import render_to_string

    from accounts.models import CustomerAccount
    from accounts.services import _get_featured_products, _get_next_available_date
    from accounts.views import make_shop_auto_login_token
    from notifications.context.order_invoice import build_order_reminder_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text

    account_id = context_ids.get("account_id")
    if account_id is None:
        raise MailgunPermanent("order_reminder renderer needs context_ids['account_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        account = CustomerAccount.objects.select_related("tenant", "user", "customer").get(
            pk=account_id
        )
    except CustomerAccount.DoesNotExist as exc:
        raise MailgunPermanent(f"order_reminder: account {account_id} not found") from exc

    if account.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_reminder: tenant mismatch (expected {tenant_id}, got {account.tenant_id})"
        )

    featured = _get_featured_products(account.tenant)
    next_date = _get_next_available_date(account.tenant)
    token = make_shop_auto_login_token(account.user_id)
    shop_url = account.tenant.get_shop_url()
    auto_login_url = f"{shop_url}/account/auto-login/{token}/"
    context = build_order_reminder_context(
        account, featured_products=featured, next_date=next_date, shop_url=auto_login_url
    )
    subject = str(context.get("subject", "Tijd om te bestellen!"))
    html_body = render_to_string("notifications/order_reminder.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(account.tenant)

    return subject, html_body, plain_body, from_email


def render_auto_recurring_order_created(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Render de mail "Je bestelling van ... staat klaar" voor een order uit een vaste bestelling."""
    from django.template.loader import render_to_string

    from notifications.context.vaste_bestelling_klaar import (
        build_vaste_bestelling_klaar_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order
    from recurring_orders.models import OrderSchedule

    order_id = context_ids.get("order_id")
    schedule_id = context_ids.get("schedule_id")
    if order_id is None or schedule_id is None:
        raise MailgunPermanent(
            "auto_recurring_order_created renderer needs context_ids['order_id'] "
            "and context_ids['schedule_id']"
        )

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"auto_recurring_order_created: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"auto_recurring_order_created: tenant mismatch "
            f"(expected {tenant_id}, got {order.tenant_id})"
        )

    try:
        schedule = OrderSchedule.objects.get(pk=schedule_id, tenant_id=tenant_id)
    except OrderSchedule.DoesNotExist as exc:
        raise MailgunPermanent(
            f"auto_recurring_order_created: schedule {schedule_id} not found in tenant {tenant_id}"
        ) from exc

    context = build_vaste_bestelling_klaar_context(order, schedule)
    subject = str(context.get("subject", "Je bestelling staat klaar"))
    html_body = render_to_string("emails/auto_recurring_order_created.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email


def render_auto_recurring_paused(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de pauze-bevestigingsmail (klant) voor een herhaalafspraak.

    context_ids bevat alleen ids/datum, geen klantdata: `schedule_id` en
    `resume_date` (ISO-string). Alles wordt fail-closed geresolved; ontbrekende
    of onparseerbare data -> MailgunPermanent (geen stil-lege mail).
    """
    from datetime import date

    from django.template.loader import render_to_string

    from notifications.context.recurring_orders import (
        build_auto_recurring_paused_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import OrderSchedule

    schedule_id = context_ids.get("schedule_id")
    resume_date_raw = context_ids.get("resume_date")
    if schedule_id is None or not resume_date_raw:
        raise MailgunPermanent(
            "auto_recurring_paused renderer needs context_ids['schedule_id'] "
            "and context_ids['resume_date']"
        )

    try:
        resume_date = date.fromisoformat(str(resume_date_raw))
    except ValueError as exc:
        raise MailgunPermanent(
            f"auto_recurring_paused: onparseerbare resume_date {resume_date_raw!r}"
        ) from exc

    try:
        schedule = OrderSchedule.objects.select_related("tenant", "customer").get(
            pk=schedule_id, tenant_id=tenant_id
        )
    except OrderSchedule.DoesNotExist as exc:
        raise MailgunPermanent(
            f"auto_recurring_paused: schedule {schedule_id} not found in tenant {tenant_id}"
        ) from exc

    # Sla over geeft de overgeslagen dag mee; de mail zegt dan welke levering vervalt.
    skipped_raw = context_ids.get("skipped_date")
    try:
        overgeslagen = date.fromisoformat(str(skipped_raw)) if skipped_raw else None
    except ValueError:
        overgeslagen = None
    context = build_auto_recurring_paused_context(schedule, resume_date, overgeslagen=overgeslagen)
    # COMMIT_15: eenmalige aanpassingen die door de pauze vervielen.
    from notifications.context.uitzondering_vervallen import vervallen_zin
    from notifications.email_queue.render_language import huidige_presentatietaal

    context["vervallen_zin"] = vervallen_zin(
        context_ids.get("vervallen") or [], huidige_presentatietaal()
    )
    subject = str(context.get("subject", "Je automatische bestelling is gepauzeerd"))
    html_body = render_to_string("emails/auto_recurring_paused.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(schedule.tenant)

    return subject, html_body, plain_body, from_email


def render_recurring_closure_shifted(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de klantmail bij een vaste bestelling die door een sluiting opschuift.

    context_ids bevat alleen ids en datums: `schedule_id`, `closed_date` en
    `new_date` (ISO-strings). De tekst uit het sluitingsbericht wordt hier pas
    opgehaald, zodat er geen vrije bakkerstekst in de task-args belandt en de
    zichtbaarheidsregel op verzendmoment geldt. Is de mededeling stil (of
    inmiddels weg), dan valt de mail terug op de standaardzin.
    """
    from datetime import date

    from django.template.loader import render_to_string

    from announcements.services import customer_visible_closure_message_for
    from notifications.context.recurring_orders import (
        build_recurring_closure_shifted_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import OrderSchedule

    schedule_id = context_ids.get("schedule_id")
    closed_raw = context_ids.get("closed_date")
    new_raw = context_ids.get("new_date")
    if schedule_id is None or not closed_raw or not new_raw:
        raise MailgunPermanent(
            "recurring_closure_shifted renderer needs context_ids['schedule_id'], "
            "['closed_date'] and ['new_date']"
        )

    try:
        closed_date = date.fromisoformat(str(closed_raw))
        new_date = date.fromisoformat(str(new_raw))
    except ValueError as exc:
        raise MailgunPermanent(
            f"recurring_closure_shifted: onparseerbare datum {closed_raw!r} / {new_raw!r}"
        ) from exc

    try:
        schedule = OrderSchedule.objects.select_related(
            "tenant", "customer", "template__pickup_location"
        ).get(pk=schedule_id, tenant_id=tenant_id)
    except OrderSchedule.DoesNotExist as exc:
        raise MailgunPermanent(
            f"recurring_closure_shifted: schedule {schedule_id} not found in tenant {tenant_id}"
        ) from exc

    location = schedule.template.pickup_location if schedule.template else None
    closure_message = customer_visible_closure_message_for(schedule.tenant, location, closed_date)

    context = build_recurring_closure_shifted_context(
        schedule, closed_date, new_date, closure_message
    )
    # COMMIT_15: een eenmalige aanpassing op de gesloten dag (of buiten de reeks) vervalt.
    # De zin staat in de mailtaal, net als de rest van deze mail (78T003).
    from notifications.context.uitzondering_vervallen import vervallen_zin
    from notifications.email_queue.render_language import huidige_presentatietaal

    context["vervallen_zin"] = vervallen_zin(
        context_ids.get("vervallen") or [], huidige_presentatietaal()
    )
    subject = str(context.get("subject", "Je vaste bestelling schuift op"))
    html_body = render_to_string("emails/recurring_closure_shifted.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(schedule.tenant)

    return subject, html_body, plain_body, from_email


def _display_date(value: Any) -> str:
    """Zet een ISO-datum uit de task-args om naar een leesbare NL-datum.

    De omzetting gebeurt HIER en niet in het template, omdat `|date:"j F Y"` op
    een string altijd een LEGE string teruggeeft (Django-gedrag, gemeten op 5.2).
    Een template-filter is dus geen veilige plek voor deze conversie: een waarde
    die niet precies een `date` is verdwijnt stil uit de mail, en dat is fataal
    in een melding die juist een vastzitter zichtbaar moet houden.

    Contract:

    - Een geldige ISO-datum wordt "1 augustus 2026".
    - Een lege waarde (None, "") wordt "", zodat het template er nog steeds op
      kan testen met `{% if %}`.
    - Een onparseerbare waarde komt terug als de ruwe tekst. Rommelig in de mail,
      maar zichtbaar. Nooit stil weg, en nooit een renderer die struikelt: een
      mail die niet aankomt is erger dan een lelijke regel.
    """
    from datetime import date

    from django.utils.formats import date_format
    from django.utils.translation import override as translation_override

    if not value:
        return ""
    try:
        parsed = date.fromisoformat(str(value))
    except ValueError:
        return str(value)
    with translation_override("nl"):
        return str(date_format(parsed, "j F Y"))


def render_tenant_vacation_skip_notice(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render gebundelde tenant-notificatie bij sluiting-skip van herhaal-orders."""
    from django.template.loader import render_to_string

    from core.models import Tenant
    from notifications.context.recurring_orders import (
        build_tenant_vacation_skip_notice_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import OrderSchedule

    skips_raw = context_ids.get("skips")
    if not skips_raw:
        raise MailgunPermanent("tenant_vacation_skip_notice renderer needs context_ids['skips']")

    try:
        tenant = Tenant.objects.get(pk=tenant_id)
    except Tenant.DoesNotExist as exc:
        raise MailgunPermanent(
            f"tenant_vacation_skip_notice: tenant {tenant_id} not found"
        ) from exc

    # Resolveer schedule-id -> klantnaam aan render-tijd (geen klantdata in task-args).
    schedule_ids = [s["schedule_id"] for s in skips_raw]
    name_by_id = dict(
        # tenant-unscoped: id-lijst uit interne skip-taakargs, geen klantinput
        OrderSchedule.objects.filter(id__in=schedule_ids)
        .select_related("customer")
        .values_list("id", "customer__name")
    )
    skips = [
        {
            "customer": name_by_id.get(s["schedule_id"], "Onbekende klant"),
            "date": _display_date(s["date"]),
            "reason": s.get("reason", "Gesloten"),
            # None als het doorschuiven niet lukte; het template meldt dat apart.
            "new_date": _display_date(s.get("new_date")),
        }
        for s in skips_raw
    ]

    context = build_tenant_vacation_skip_notice_context(tenant, skips)
    subject = str(context.get("subject", "Herhaal-orders overgeslagen"))
    html_body = render_to_string("emails/tenant_vacation_skip_notice.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(tenant)

    return subject, html_body, plain_body, from_email


def render_order_modified(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
    """Render bevestigingsmail bij een door de klant zelf gewijzigde bestelling (COMMIT_18)."""
    from django.template.loader import render_to_string

    from notifications.context.order_lifecycle import build_order_modified_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("order_modified renderer needs context_ids['order_id']")

    try:
        # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
        order = Order.objects.select_related("tenant", "customer", "pickup_location").get(
            pk=order_id
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"order_modified: order {order_id} not found") from exc

    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_modified: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )

    context = build_order_modified_context(order)
    subject = str(context.get("subject", "Je wijziging is verwerkt"))
    html_body = render_to_string("emails/order_modified.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(order.tenant)

    return subject, html_body, plain_body, from_email
