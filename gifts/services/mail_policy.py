"""Mailbeleid voor cadeauorders (specs 34-36).

Contract (besluiten sep 2026): een cadeauorder krijgt de bestelbevestiging,
"klaar om op te halen" (besluit 26 sep 2026) en de doorgeefmail twee dagen na het
ophalen (``gifts/services/forward_mail.py``). De bakherinnering en het
reviewverzoek vervallen voor zo'n order.

Noodzakelijke mails (wijziging, annulering, betaalprobleem), een gevraagde
factuur en de bevestiging zelf (ook als herverzending) gaan gewoon.

Eén bron voor elke laag: cronselectie, enqueue, directe service, herverzending
en de queue-worker vlak vóór verzending. De toets leest de opgeslagen binding
(``GiftGrant.order``) per mailtype, nooit onderwerp of tekst, en raakt geen
klantvoorkeuren: andere orders van dezelfde klant houden hun mails.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from gifts.models import GiftGrant

if TYPE_CHECKING:
    from orders.models import Order

GIFT_NO_ROUTINE_MAIL = "Een bestelling met een cadeau krijgt deze mail niet."

# Vaste lijst per mailtype; alles daarbuiten gaat door. De klaar-mail
# (ready_for_pickup) gaat bewust wel door: ook een cadeauklant moet weten dat
# het broodje klaarligt (besluit 26 sep 2026).
GIFT_SUPPRESSED_MAIL_TYPES = frozenset({"baking_reminder", "review_google", "review_rating"})


def gift_suppresses_mail(tenant_id: int, order_id: int, mail_type: str) -> bool:
    """Of deze mail voor deze order wegvalt omdat er een cadeau aan hangt.

    Voor een type buiten ``GIFT_SUPPRESSED_MAIL_TYPES`` False zonder query;
    anders één tenantgebonden query op de binding.
    """
    if mail_type not in GIFT_SUPPRESSED_MAIL_TYPES:
        return False
    return GiftGrant.objects.filter(tenant_id=tenant_id, order_id=order_id).exists()


def order_gets_mail(order: Order, mail_type: str) -> bool:
    """Mag deze mail naar de klant van deze order? Omgekeerde van de toets hierboven."""
    if order.pk is None:
        return True
    return not gift_suppresses_mail(order.tenant_id, order.pk, mail_type)
