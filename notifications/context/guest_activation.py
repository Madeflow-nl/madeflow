"""Mailcontext voor de vaste bestelling als gast (besluit B4).

Eén mail na betalen: de gewone orderbevestiging krijgt het onderwerp "Bevestig je
vaste bestelling" en bovenaan één activatieknop. De drie losse mails (herinnering,
staat aan, niet gestart) staan in ``guest_activation_mails.py``. De link wordt
hier op verzendmoment gemaakt, altijd op het shop-domein van de bakkerij, zodat er
nooit een token in de queue staat.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext

from core.services.host_urls import host_url

from ._helpers import _in_mailtaal

if TYPE_CHECKING:
    from orders.models import Order
    from recurring_orders.models import RecurringCheckoutIntent

#: Zo lang na betalen wacht de orderbevestiging op het klaarzetten van de activatie;
#: daarna gaat de gewone bevestiging uit, zodat een klant nooit zonder bevestiging zit.
#: Ruim binnen de retry-duur van de mailqueue (8 pogingen, backoff tot 128 s, samen
#: ruim 4 minuten; ``notifications/email_queue/tasks.py``), anders belandt de mail in
#: de dead-letter. Het klaarzetten zelf gebeurt direct na de webhook, in seconden.
ACTIVATION_PENDING_GRACE = timedelta(seconds=60)


class ActivationNotReady(Exception):
    """De betaalde gastwens is nog niet klaargezet; de mail moet even wachten."""


def guest_intent_for_order(order: Order) -> RecurringCheckoutIntent | None:
    """De checkout-wens met activatieplicht van deze order, of None."""
    from recurring_orders.models import RecurringCheckoutIntent

    intent: RecurringCheckoutIntent | None = (
        RecurringCheckoutIntent.objects.for_tenant(order.tenant)
        .select_related("tenant", "customer", "activated_schedule", "source_order")
        .filter(source_order=order, requires_activation=True)
        .first()
    )
    return intent


@_in_mailtaal
def build_activation_block(order: Order) -> dict[str, Any]:
    """Het activatieblok voor de orderbevestiging, of een lege dict.

    Waarheids-contract: alleen bij een wens op ``awaiting_activation``. Staat hij nog op
    ``pending`` terwijl de order net betaald is, dan ``ActivationNotReady`` (de renderer
    maakt daar een retry van). Overschrijft het onderwerp, zet het wekelijkse aanbod en
    de losse accountuitnodiging uit: één knop. Teksten in de mailtaal (78T007).
    """
    from recurring_orders.models import INTENT_STATUS_AWAITING_ACTIVATION, INTENT_STATUS_PENDING

    intent = guest_intent_for_order(order)
    if intent is None:
        return {}
    if intent.status == INTENT_STATUS_PENDING and _paid_recently(order):
        raise ActivationNotReady(f"order {order.pk}: activatie nog niet klaargezet")
    if intent.status != INTENT_STATUS_AWAITING_ACTIVATION:
        return {}
    from recurring_orders.services.guest_activation import ROUTE_EXISTING_ACCOUNT, activation_route

    bestaand = activation_route(intent) == ROUTE_EXISTING_ACCOUNT
    return {
        **activation_summary(intent),
        "activation_show": True,
        "activation_url": activation_url(intent),
        "activation_cta": activation_cta(intent),
        "activation_intro": (
            gettext("Klik hieronder en log in; daarmee start je vaste bestelling.")
            if bestaand
            else gettext(
                "Klik hieronder om je account aan te maken; daarmee start ook je vaste bestelling."
            )
        ),
        "subject": gettext("Bevestig je vaste bestelling"),
        "preheader": gettext("Nog één stap: bevestig je vaste bestelling"),
        "recurring_offer_show": False,
        "create_account_url": "",
    }


def activation_cta(intent: RecurringCheckoutIntent) -> str:
    """Knoptekst: inloggen bij een bestaand account, anders een account aanmaken.

    In de actieve taal; beide aanroepers draaien in de mailtaal (78T007).
    """
    from recurring_orders.services.guest_activation import ROUTE_EXISTING_ACCOUNT, activation_route

    if activation_route(intent) == ROUTE_EXISTING_ACCOUNT:
        return gettext("Log in en bevestig")
    return gettext("Bevestig en maak je account aan")


def activation_url(intent: RecurringCheckoutIntent) -> str:
    """De activatielink op het shop-domein van de bakkerij; zonder domein geen link."""
    from recurring_orders.services.guest_activation_token import make_activation_token

    shop_domain = intent.tenant.get_shop_domain()
    if not shop_domain:
        raise ValueError(f"tenant {intent.tenant_id} heeft geen shop-domein")
    return f"{host_url(shop_domain)}/vaste-bestelling/activeren/{make_activation_token(intent)}/"


def activation_summary(intent: RecurringCheckoutIntent) -> dict[str, Any]:
    """Ritme, deadline en de standaardkaart "Je vaste bestelling" (met productfoto's).

    Waarheids-contract: de kaart komt uit ``recurring_kaart_context``, dezelfde kaart als
    in de andere herhaalmails; alleen ``kaart_*``-sleutels, zodat de afhaalgegevens van
    de orderbevestiging nooit worden overschreven. Zonder klaargezette herhaling leeg.
    """
    from notifications.email_queue.render_language import huidige_presentatietaal
    from recurring_orders.services.mandate_overview import build_schedule_overview

    from .factuurritme import factuurritme_taal
    from .kaart_taal import ritme_kop
    from .recurring_orders import recurring_kaart_context

    # Ritme, deadline en betaalritme in de mailtaal (78T006); NL ongewijzigd.
    taal = huidige_presentatietaal()
    schedule = intent.activated_schedule
    context: dict[str, Any] = {
        "activation_ritme": "",
        "activation_deadline": deadline_text(intent.activation_expires_at, taal),
        "kaart_regels": [],
        "activation_factuurritme": factuurritme_taal(intent.customer, incasso=True),
    }
    if schedule is not None:
        overview = build_schedule_overview(schedule, intent.customer)
        if schedule.next_run_date is not None:
            with translation.override(taal):
                context["activation_ritme"] = gettext("%(ritme)s, voor het eerst op %(datum)s") % {
                    "ritme": ritme_kop(overview),
                    "datum": _dag_zonder_jaar(schedule.next_run_date),
                }
        context.update(recurring_kaart_context(overview, intent.tenant.get_shop_domain() or ""))
    return context


def deadline_text(moment: datetime | None, taal: str = "nl") -> str:
    """ "woensdag 16 september 13:00", in de lokale tijd van de bakkerij, in `taal`."""
    if moment is None:
        return ""
    lokaal = timezone.localtime(moment)
    with translation.override(taal):
        return f"{_dag_zonder_jaar(lokaal.date())} {lokaal:%H:%M}"


#: Dag voluit zonder jaar per taal (78T006); NL blijft `format_date_nl` zonder jaar.
_DAG_FORMAAT = {"en": "l j F", "de": "l, j. F", "fr": "l j F"}


def _dag_zonder_jaar(dag: date) -> str:
    """ "woensdag 16 september" in de actieve taal."""
    from recurring_orders.services.mandate_overview import format_date_nl

    formaat = _DAG_FORMAAT.get(translation.get_language() or "nl")
    if formaat is None:
        return _zonder_jaar(format_date_nl(dag))
    return str(date_format(dag, formaat))


def _zonder_jaar(tekst: str) -> str:
    delen = tekst.split()
    return " ".join(delen[:-1]) if delen and delen[-1].isdigit() else tekst


def _paid_recently(order: Order) -> bool:
    paid_at = (
        order.payments.filter(status="paid", paid_at__isnull=False)
        .order_by("-paid_at")
        .values_list("paid_at", flat=True)
        .first()
    )
    moment = paid_at or getattr(order, "updated_at", None)
    return moment is not None and timezone.now() - moment < ACTIVATION_PENDING_GRACE
