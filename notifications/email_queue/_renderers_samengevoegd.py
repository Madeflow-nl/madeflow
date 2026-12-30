"""Renderer van de samenvoegmail (PLAN_LEVERING_ANDERE_DAG COMMIT_8).

Eigen module zodat `_renderers.py` niet verder groeit (zoals `_renderers_boekhouding`).
"""

from __future__ import annotations

from datetime import date
from typing import Any

MAIL_TYPE = "recurring_levering_samengevoegd"


def render_recurring_levering_samengevoegd(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render "Je levering van ... is toegevoegd aan je bestelling van ...".

    context_ids: `order_id` (de losse bestelling), `schedule_id` en `run_date` (ISO). Alles
    fail-closed: ontbreekt iets of hoort het bij een andere tenant, dan `MailgunPermanent`.
    """
    from django.template.loader import render_to_string

    from notifications.context.levering_samengevoegd import (
        build_levering_samengevoegd_context,
    )
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order
    from recurring_orders.models import OrderSchedule

    order_id = context_ids.get("order_id")
    schedule_id = context_ids.get("schedule_id")
    run_date_raw = context_ids.get("run_date")
    if order_id is None or schedule_id is None or not run_date_raw:
        raise MailgunPermanent(f"{MAIL_TYPE} needs order_id, schedule_id and run_date")
    try:
        run_date = date.fromisoformat(str(run_date_raw))
    except ValueError as exc:
        raise MailgunPermanent(f"{MAIL_TYPE}: onparseerbare run_date {run_date_raw!r}") from exc
    # tenant-unscoped: de tenant zit in het filter (tenant_id uit de queue-rij), vóór context en rendering.
    order = (
        Order.objects.select_related("tenant", "customer", "pickup_location")
        .filter(pk=order_id, tenant_id=tenant_id)
        .first()
    )
    schedule = OrderSchedule.objects.filter(pk=schedule_id, tenant_id=tenant_id).first()
    if order is None or schedule is None:
        raise MailgunPermanent(f"{MAIL_TYPE}: order of schedule niet in tenant {tenant_id}")

    context = build_levering_samengevoegd_context(order, schedule, run_date)
    html_body = render_to_string("emails/recurring_levering_samengevoegd.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(order.tenant),
    )
