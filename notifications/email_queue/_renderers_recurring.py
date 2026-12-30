"""Renderers voor de mails rond vaste bestellingen met automatische incasso.

Eigen module naast ``_renderers.py``: dat bestand raakte met deze drie mails de
harde grens van 1000 regels (``architecture-size``). Bij elkaar horen ze ook
inhoudelijk: de uitnodiging, de bevestiging en de vervallen bestelling.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from typing import Any

from core.services.host_urls import host_url


def render_recurring_schedule_created(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de bevestiging van een vaste bestelling zonder incasso."""
    from django.template.loader import render_to_string

    from notifications.context.recurring_orders import (
        build_recurring_schedule_created_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import OrderSchedule

    schedule_id = context_ids.get("schedule_id")
    if schedule_id is None:
        raise MailgunPermanent(
            "recurring_schedule_created renderer needs context_ids['schedule_id']"
        )

    schedule = (
        OrderSchedule.objects.filter(pk=schedule_id, tenant_id=tenant_id)
        .select_related(
            "tenant",
            "customer",
            "customer__price_category",
            "template",
            "template__pickup_location",
        )
        .prefetch_related("template__lines__product")
        .first()
    )
    if schedule is None:
        raise MailgunPermanent(
            f"recurring_schedule_created: herhaling {schedule_id} niet gevonden "
            f"in tenant {tenant_id}"
        )

    context = build_recurring_schedule_created_context(schedule)
    subject = str(context.get("subject", "Je vaste bestelling staat"))
    html_body = render_to_string("emails/recurring_schedule_created.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(schedule.tenant)
    return subject, html_body, plain_body, from_email


def render_recurring_schedule_stopped(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de mail "Je vaste bestelling is gestopt" (alleen `schedule_id`, fail-closed)."""
    from django.template.loader import render_to_string

    from notifications.context.vaste_bestelling_gestopt import (
        build_vaste_bestelling_gestopt_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import OrderSchedule

    schedule_id = context_ids.get("schedule_id")
    if schedule_id is None:
        raise MailgunPermanent(
            "recurring_schedule_stopped renderer needs context_ids['schedule_id']"
        )
    schedule = (
        OrderSchedule.objects.filter(pk=schedule_id, tenant_id=tenant_id)
        .select_related("tenant", "customer")
        .first()
    )
    if schedule is None:
        raise MailgunPermanent(
            f"recurring_schedule_stopped: vaste bestelling {schedule_id} niet gevonden "
            f"in tenant {tenant_id}"
        )
    context = build_vaste_bestelling_gestopt_context(schedule)
    subject = str(context.get("subject", "Je vaste bestelling is gestopt"))
    html_body = render_to_string("emails/recurring_schedule_stopped.html", context)
    plain_body = html_to_plain_text(html_body)
    return subject, html_body, plain_body, _get_from_email(schedule.tenant)


def render_recurring_niet_ingepland_bakker(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de melding aan de bakker dat een afwijkende levering niet helemaal paste."""
    from django.template.loader import render_to_string

    from notifications.context.niet_ingepland import build_niet_ingepland_bakker_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent(
            "recurring_niet_ingepland_bakker renderer needs context_ids['order_id']"
        )
    order = (
        Order.objects.filter(pk=order_id, tenant_id=tenant_id)
        .select_related("tenant", "customer")
        .first()
    )
    if order is None:
        raise MailgunPermanent(
            f"recurring_niet_ingepland_bakker: order {order_id} niet gevonden in tenant {tenant_id}"
        )
    context = build_niet_ingepland_bakker_context(order)
    html_body = render_to_string("emails/recurring_niet_ingepland_bakker.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(order.tenant),
    )


def render_recurring_start_mislukt_bakker(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de melding aan de bakker dat een betaalde vaste bestelling niet kon starten."""
    from django.template.loader import render_to_string

    from notifications.context.start_mislukt import build_start_mislukt_bakker_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import RecurringCheckoutIntent

    intent_id = context_ids.get("intent_id")
    if intent_id is None:
        raise MailgunPermanent(
            "recurring_start_mislukt_bakker renderer needs context_ids['intent_id']"
        )
    intent = (
        RecurringCheckoutIntent.objects.filter(pk=intent_id, tenant_id=tenant_id)
        .select_related("tenant", "customer", "source_order")
        .first()
    )
    if intent is None:
        raise MailgunPermanent(
            f"recurring_start_mislukt_bakker: intentie {intent_id} niet gevonden in tenant {tenant_id}"
        )
    context = build_start_mislukt_bakker_context(intent, str(context_ids.get("reden") or ""))
    html_body = render_to_string("emails/recurring_start_mislukt_bakker.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(intent.tenant),
    )


def render_recurring_mandate_request(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de mail "Bevestig je vaste bestelling".

    context_ids bevat alleen ``mandate_id``. De bevestiglink wordt hier gemaakt,
    op verzendmoment: zo staat er nooit een token in de task-args van de queue
    en hoort de link altijd bij de laatst verstuurde uitnodiging. Een machtiging
    die inmiddels niet meer op `pending` staat levert geen mail op.
    """
    from django.template.loader import render_to_string

    from notifications.context.recurring_orders import (
        build_recurring_mandate_request_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from payments.models import DirectDebitMandate
    from recurring_orders.services.mandate_invite import make_mandate_invite_token

    mandate_id = context_ids.get("mandate_id")
    if mandate_id is None:
        raise MailgunPermanent("recurring_mandate_request renderer needs context_ids['mandate_id']")

    mandate = (
        DirectDebitMandate.objects.filter(pk=mandate_id, tenant_id=tenant_id)
        .select_related("tenant", "customer", "customer__price_category", "schedule")
        .first()
    )
    if mandate is None:
        raise MailgunPermanent(
            f"recurring_mandate_request: mandaat {mandate_id} niet gevonden in tenant {tenant_id}"
        )
    if mandate.status != DirectDebitMandate.STATUS_PENDING:
        raise MailgunPermanent(
            f"recurring_mandate_request: mandaat {mandate_id} staat op {mandate.status}"
        )

    shop_domain = mandate.tenant.get_shop_domain()
    if not shop_domain:
        raise MailgunPermanent(
            f"recurring_mandate_request: tenant {tenant_id} heeft geen shop-domein"
        )
    token = make_mandate_invite_token(mandate)
    confirm_url = f"{host_url(shop_domain)}/herhaling/bevestigen/{token}/"

    context = build_recurring_mandate_request_context(mandate, confirm_url)
    subject = str(context.get("subject", "Bevestig je vaste bestelling"))
    html_body = render_to_string("emails/recurring_mandate_request.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(mandate.tenant)

    return subject, html_body, plain_body, from_email


def render_recurring_mandate_confirmed(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de mail "Je vaste bestelling is bevestigd".

    context_ids draagt ``mandate_id`` en optioneel ``password_url``: die link
    wordt bij het activeren gemaakt (hij hangt aan een token dat maar één keer
    te maken is) en kan hier dus niet opnieuw ontstaan.
    """
    from django.template.loader import render_to_string

    from notifications.context.recurring_orders import (
        build_recurring_mandate_confirmed_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from payments.models import DirectDebitMandate

    mandate_id = context_ids.get("mandate_id")
    if mandate_id is None:
        raise MailgunPermanent(
            "recurring_mandate_confirmed renderer needs context_ids['mandate_id']"
        )

    mandate = (
        DirectDebitMandate.objects.filter(pk=mandate_id, tenant_id=tenant_id)
        .select_related("tenant", "customer", "customer__price_category", "schedule")
        .first()
    )
    if mandate is None:
        raise MailgunPermanent(
            f"recurring_mandate_confirmed: mandaat {mandate_id} niet gevonden in tenant {tenant_id}"
        )

    password_url = str(context_ids.get("password_url") or "")
    context = build_recurring_mandate_confirmed_context(mandate, password_url)
    subject = str(context.get("subject", "Je vaste bestelling is bevestigd"))
    html_body = render_to_string("emails/recurring_mandate_confirmed.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(mandate.tenant)

    return subject, html_body, plain_body, from_email


def render_recurring_order_cancelled_by_closure(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de klantmail bij een herhaal-bestelling die door een sluiting vervalt.

    context_ids draagt alleen ids en datums: ``schedule_id``, ``cancelled_date``
    en optioneel ``next_date`` (ISO-strings). De sluitingstekst wordt hier pas
    opgehaald, zodat er geen vrije bakkerstekst in de queue-args belandt en de
    zichtbaarheidsregel op verzendmoment geldt.
    """
    from datetime import date

    from django.template.loader import render_to_string

    from announcements.services import customer_visible_closure_message_for
    from notifications.context.recurring_orders import (
        build_recurring_order_cancelled_by_closure_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import OrderSchedule

    schedule_id = context_ids.get("schedule_id")
    cancelled_raw = context_ids.get("cancelled_date")
    if schedule_id is None or not cancelled_raw:
        raise MailgunPermanent(
            "recurring_order_cancelled_by_closure renderer needs context_ids"
            "['schedule_id'] and ['cancelled_date']"
        )

    try:
        cancelled_date = date.fromisoformat(str(cancelled_raw))
        next_raw = context_ids.get("next_date")
        next_date = date.fromisoformat(str(next_raw)) if next_raw else None
    except ValueError as exc:
        raise MailgunPermanent(
            f"recurring_order_cancelled_by_closure: onparseerbare datum {cancelled_raw!r}"
        ) from exc

    schedule = (
        OrderSchedule.objects.filter(pk=schedule_id, tenant_id=tenant_id)
        .select_related("tenant", "customer", "template", "template__pickup_location")
        .first()
    )
    if schedule is None:
        raise MailgunPermanent(
            f"recurring_order_cancelled_by_closure: herhaling {schedule_id} niet gevonden "
            f"in tenant {tenant_id}"
        )

    location = schedule.template.pickup_location if schedule.template else None
    message = customer_visible_closure_message_for(schedule.tenant, location, cancelled_date)
    context = build_recurring_order_cancelled_by_closure_context(
        schedule, cancelled_date, next_date, message
    )
    subject = str(context.get("subject", "Je vaste bestelling vervalt een keer"))
    html_body = render_to_string("emails/recurring_order_cancelled_by_closure.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(schedule.tenant)

    return subject, html_body, plain_body, from_email


def _render_mandate_ended(
    tenant_id: int, context_ids: dict[str, Any], *, vervallen: bool
) -> tuple[str, str, str, str]:
    """Gedeelde renderer voor "aanvraag ingetrokken" en "aanvraag vervallen".

    Beide mails vertellen hetzelfde: er komt geen vaste bestelling, er is niets
    afgeschreven, en een nieuwe aanvraag kan altijd. Alleen de aanleiding
    verschilt, en die zit in het template en de onderwerpregel.
    """
    from django.template.loader import render_to_string

    from notifications.context.recurring_orders import (
        build_recurring_mandate_ended_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from payments.models import DirectDebitMandate

    soort = "recurring_mandate_expired" if vervallen else "recurring_mandate_withdrawn"
    mandate_id = context_ids.get("mandate_id")
    if mandate_id is None:
        raise MailgunPermanent(f"{soort} renderer needs context_ids['mandate_id']")

    mandate = (
        DirectDebitMandate.objects.filter(pk=mandate_id, tenant_id=tenant_id)
        .select_related("tenant", "customer")
        .first()
    )
    if mandate is None:
        raise MailgunPermanent(f"{soort}: mandaat {mandate_id} niet gevonden in tenant {tenant_id}")

    context = build_recurring_mandate_ended_context(mandate, vervallen=vervallen)
    subject = str(context.get("subject", "Je aanvraag voor een vaste bestelling"))
    template = (
        "emails/recurring_mandate_expired.html"
        if vervallen
        else "emails/recurring_mandate_withdrawn.html"
    )
    html_body = render_to_string(template, context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(mandate.tenant)

    return subject, html_body, plain_body, from_email


def render_recurring_mandate_withdrawn(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de mail "Je aanvraag is ingetrokken"."""
    return _render_mandate_ended(tenant_id, context_ids, vervallen=False)


def render_recurring_mandate_expired(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de mail "Je aanvraag is vervallen"."""
    return _render_mandate_ended(tenant_id, context_ids, vervallen=True)


def render_recurring_extra_added(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de bevestiging bij een eenmalig toegevoegd product.

    context_ids bevat alleen ids: `extra_id`. De extra wordt fail-closed binnen
    de tenant van de wachtrij-taak opgezocht; een extra uit een andere tenant
    bestaat hier niet en levert MailgunPermanent, nooit een stil-lege mail.
    """
    from django.template.loader import render_to_string

    from notifications.context.recurring_orders import build_recurring_extra_added_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import ScheduleExtraLine

    extra_id = context_ids.get("extra_id")
    if extra_id is None:
        raise MailgunPermanent("recurring_extra_added renderer needs context_ids['extra_id']")

    try:
        extra = ScheduleExtraLine.objects.select_related(
            "product", "schedule__tenant", "schedule__customer", "schedule__template"
        ).get(pk=extra_id, tenant_id=tenant_id)
    except ScheduleExtraLine.DoesNotExist as exc:
        raise MailgunPermanent(
            f"recurring_extra_added: extra {extra_id} not found in tenant {tenant_id}"
        ) from exc

    context = build_recurring_extra_added_context(extra)
    subject = str(context.get("subject", "Je vaste bestelling: één keer iets extra's"))
    html_body = render_to_string("emails/recurring_extra_added.html", context)
    plain_body = html_to_plain_text(html_body)
    from_email = _get_from_email(extra.schedule.tenant)

    return subject, html_body, plain_body, from_email


def render_recurring_order_adjusted(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render "Je bestelling van {dag datum} is eenmalig aangepast".

    context_ids: `order_id`, `schedule_id`, `product_id`, `quantity`, `richting`
    (erbij/eraf). Alleen ids: bij weghalen bestaat de extra-rij niet meer. Alles
    fail-closed binnen de tenant van de taak; iets onvindbaars is MailgunPermanent.
    """
    from django.template.loader import render_to_string

    from notifications.context.recurring_order_adjusted import (
        build_recurring_order_adjusted_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order
    from products.models import Product
    from recurring_orders.models import OrderSchedule

    richting = context_ids.get("richting")
    if richting not in ("erbij", "eraf"):
        raise MailgunPermanent(f"recurring_order_adjusted: onbekende richting {richting!r}")
    try:
        order = Order.objects.select_related("tenant", "customer").get(
            pk=context_ids["order_id"], tenant_id=tenant_id
        )
        schedule = OrderSchedule.objects.select_related("customer").get(
            pk=context_ids["schedule_id"], tenant_id=tenant_id
        )
        product = Product.objects.get(pk=context_ids["product_id"], tenant_id=tenant_id)
        quantity = int(context_ids["quantity"])
    except (KeyError, ValueError, Order.DoesNotExist, OrderSchedule.DoesNotExist) as exc:
        raise MailgunPermanent(f"recurring_order_adjusted: context onvolledig: {exc}") from exc
    except Product.DoesNotExist as exc:
        raise MailgunPermanent("recurring_order_adjusted: product niet in tenant") from exc

    context = build_recurring_order_adjusted_context(order, schedule, product, quantity, richting)
    subject = str(context["subject"])
    html_body = render_to_string("emails/recurring_order_adjusted.html", context)
    return subject, html_body, html_to_plain_text(html_body), _get_from_email(order.tenant)


def render_recurring_schedule_changed(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render "Je vaste bestelling is aangepast" (PLAN_HERHALING_WIJZIGEN_BAKKER).

    context_ids: `schedule_id`, `door` (klant/bakkerij), `veranderingen`, `klaarstaande`,
    `verhuisd_id`, `blijft_staan_id` (zie `recurring_orders/services/vaste_bestelling_mail.py`).
    Fail-closed binnen de tenant van de taak: iets onvindbaars is MailgunPermanent.
    """
    from django.template.loader import render_to_string

    from notifications.context.recurring_schedule_changed import (
        build_recurring_schedule_changed_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import OrderSchedule

    schedule_id = context_ids.get("schedule_id")
    if not isinstance(schedule_id, int):
        raise MailgunPermanent(
            "recurring_schedule_changed renderer needs context_ids['schedule_id']"
        )
    schedule = (
        OrderSchedule.objects.filter(pk=schedule_id, tenant_id=tenant_id)
        .select_related("tenant", "customer", "customer__price_category", "template")
        .first()
    )
    if schedule is None:
        raise MailgunPermanent(
            f"recurring_schedule_changed: herhaling {context_ids.get('schedule_id')!r} "
            f"niet gevonden in tenant {tenant_id}"
        )
    if not context_ids.get("veranderingen"):
        raise MailgunPermanent("recurring_schedule_changed: geen veranderingen in context_ids")
    try:
        context = build_recurring_schedule_changed_context(schedule, context_ids)
    except (KeyError, TypeError, ValueError) as exc:
        raise MailgunPermanent(f"recurring_schedule_changed: context onvolledig: {exc}") from exc
    html_body = render_to_string("emails/recurring_schedule_changed.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(schedule.tenant),
    )


def _render_guest_activation(
    tenant_id: int, context_ids: dict[str, Any], kind: str
) -> tuple[str, str, str, str]:
    """Gedeelde renderer voor de drie losse mails van een vaste bestelling als gast.

    context_ids bevat alleen ``intent_id``; de wens wordt binnen de tenant van de
    taak opgezocht. De link (alleen bij de herinnering) wordt hier gemaakt, op het
    shop-domein van de bakkerij.
    """
    from django.template.loader import render_to_string

    from notifications.context.guest_activation_mails import build_guest_activation_mail_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from recurring_orders.models import RecurringCheckoutIntent

    intent_id = context_ids.get("intent_id")
    if not isinstance(intent_id, int):
        raise MailgunPermanent(f"guest_activation_{kind} renderer needs context_ids['intent_id']")
    intent = (
        RecurringCheckoutIntent.objects.filter(
            pk=intent_id, tenant_id=tenant_id, requires_activation=True
        )
        .select_related("tenant", "customer", "activated_schedule", "source_order")
        .first()
    )
    if intent is None:
        raise MailgunPermanent(
            f"guest_activation_{kind}: wens {intent_id} niet in tenant {tenant_id}"
        )
    if not intent.tenant.get_shop_domain():
        raise MailgunPermanent(
            f"guest_activation_{kind}: tenant {tenant_id} heeft geen shop-domein"
        )

    context = build_guest_activation_mail_context(intent, kind)
    html_body = render_to_string(f"emails/recurring_activation_{kind}.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(intent.tenant),
    )


def render_recurring_activation_reminder(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de herinnering "Nog één klik voor je vaste bestelling"."""
    return _render_guest_activation(tenant_id, context_ids, "reminder")


def render_recurring_activation_done(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render "Je vaste bestelling staat aan"."""
    return _render_guest_activation(tenant_id, context_ids, "done")


def render_recurring_activation_not_started(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render "Je vaste bestelling is niet gestart"."""
    return _render_guest_activation(tenant_id, context_ids, "not_started")
