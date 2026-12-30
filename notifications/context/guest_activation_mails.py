"""Context voor de drie losse mails van een vaste bestelling als gast.

Herinnering (48 uur), staat aan (na de klik) en niet gestart (72 uur). Het blok in
de orderbevestiging staat in ``guest_activation.py``.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.formats import date_format
from django.utils.translation import gettext

from branding.models import BrandKit
from core.services.host_urls import host_url

from ._brand import _build_brand_context
from ._footer import build_footer_context
from ._helpers import _in_mailtaal
from .guest_activation import activation_cta, activation_summary, activation_url
from .shop_links import vaste_bestelling_url

if TYPE_CHECKING:
    from recurring_orders.models import RecurringCheckoutIntent

KIND_REMINDER = "reminder"
KIND_DONE = "done"
KIND_NOT_STARTED = "not_started"


@_in_mailtaal
def build_guest_activation_mail_context(
    intent: RecurringCheckoutIntent, kind: str
) -> dict[str, Any]:
    """Context voor herinnering, staat-aan of niet-gestart (``KIND_*``).

    Draait in de mailtaal (78T004, 78T006, 78T007); alle drie de mails zijn vertaald.
    """
    tenant = intent.tenant
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(build_footer_context(intent.customer, tenant, afmeld_soort=None))
    naam = (intent.customer.name or "").split()
    context.update(activation_summary(intent))
    context.update(
        {
            "voornaam": naam[0] if naam else "",
            "bakkerij_naam": tenant.name,
            "webshop_url": host_url(tenant.get_shop_domain()),
        }
    )
    if kind == KIND_REMINDER:
        context.update(
            {
                "subject": gettext("Nog één klik voor je vaste bestelling"),
                "preheader": gettext("Je vaste bestelling staat klaar, maar is nog niet gestart"),
                "activation_url": activation_url(intent),
                "activation_cta": activation_cta(intent),
            }
        )
    elif kind == KIND_DONE:
        context.update(
            {
                "subject": gettext("Je vaste bestelling staat aan"),
                "preheader": context["activation_ritme"],
                "herhalingen_url": vaste_bestelling_url(tenant.get_shop_domain()),
            }
        )
    else:
        context.update(
            {
                "subject": gettext("Je vaste bestelling is niet gestart"),
                "preheader": gettext("Er wordt niets afgeschreven"),
                "bestel_dag": _weekday(intent),
            }
        )
    return context


def _weekday(intent: RecurringCheckoutIntent) -> str:
    """Weekdag van de losse bestelling in de actieve taal ("vrijdag", "Friday")."""
    datum = intent.source_order.pickup_date
    return str(date_format(datum, "l")) if datum else ""
