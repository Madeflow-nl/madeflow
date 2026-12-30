"""Verzendacties vanuit de orderlijst, met een reden per bestelling (verzendkoppeling.md).

De orderlijst toont een weigering bij de rij waar hij over gaat; daarom geeft deze laag per
order een reden terug in plaats van één lijst losse zinnen. De regels zelf zitten in
``markeer_ingepakt`` en ``vraag_label_aan``; hier alleen de verdeling.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from integrations.services.zending_label import LabelGeweigerd, vraag_label_aan
from orders.services.ingepakt import IngepaktGeweigerd, markeer_ingepakt
from orders.services.verzonden import VerzondenGeweigerd, markeer_bezorgd

INGEPAKT = "ingepakt"
LABEL_MAKEN = "label_maken"
BEZORGD = "bezorgd"


def voer_verzendactie_uit(
    *, tenant: Any, actie: str, orders: Iterable[Any], actor: Any, request: Any = None
) -> dict[int, str]:
    """Voer ``actie`` uit per order; geeft per order-id de reden van weigering of ``""``.

    Een bestelling die al ingepakt was, is geen fout (lege reden). Onbekende actie = elke
    order geweigerd (fail-closed).
    """
    resultaat: dict[int, str] = {}
    for order in orders:
        try:
            if actie == INGEPAKT:
                markeer_ingepakt(tenant=tenant, order=order, actor=actor, request=request)
            elif actie == LABEL_MAKEN:
                vraag_label_aan(tenant=tenant, order=order, actor=actor, request=request)
            elif actie == BEZORGD:
                markeer_bezorgd(tenant=tenant, order=order, actor=actor, request=request)
            else:
                resultaat[order.pk] = "Deze actie bestaat niet."
                continue
            resultaat[order.pk] = ""
        except (IngepaktGeweigerd, LabelGeweigerd, VerzondenGeweigerd) as exc:
            resultaat[order.pk] = str(exc)
    return resultaat
