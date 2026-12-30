"""Dagomzet: een ingewisselde enkelvoudige cadeaubon telt niet nog eens als omzet.

Een enkelvoudige bon (een ijsbon op 9%, ``vouchers/services/single_purpose.py``) is bij de
verkoop al omzet met btw geweest. Betaalt hij later (een deel van) een bestelling, dan zou die
bestelling dezelfde omzet en btw nog eens boeken. Daarom haalt de dagomzet het bondeel (incl.
btw) van de omzet van dat tarief af, en is de bonbetaling geen ontvangst: er komt geen geld
binnen en er loopt geen tegoedrekening leeg.

Contract:
- Het bondeel gaat af van de regels van het tarief van de bon in die bestelling, grootste regel
  eerst, nooit verder dan een regel groot is; de inwisselservice weigert meer dan die regels
  (``room_at_rate``), dus geen categorie wordt negatief. Twee bonnen op één bestelling delen
  de regels: wat de eerste van een regel af haalde, is voor de tweede niet meer beschikbaar.
- Klopt dat toch niet (bon groter dan de regels van zijn tarief, of geen regels van dat tarief;
  kan alleen als de grendels op het verlagen omzeild zijn): de dagomzet gaat door met wat er
  wél af kan en meldt het (``logger.error``, komt in Sentry). Eén kapotte bestelling legt de
  dagomzet van een bakkerij nooit stil.
- Btw van het bondeel: ``vat_from_incl`` over het hele bedrag (dezelfde afronding als een
  regel incl.), verdeeld over de regels naar rato van hun deel.
- Grondslag plus btw daalt per bestelling met precies het bondeel, zodat de dagomzet sluit op
  de overige betalingen.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import OuterRef, QuerySet, Subquery

from pricing.vat import allocate_pro_rata, vat_from_incl

if TYPE_CHECKING:
    from orders.models import OrderLine
    from payments.models import Payment

_ZERO = Decimal("0.00")

logger = logging.getLogger(__name__)


def met_bontarief(payments: QuerySet[Payment]) -> QuerySet[Payment]:
    """Zet ``bon_tarief`` op elke betaling: het tarief van de enkelvoudige bon, anders ``None``.

    Een subquery in dezelfde query, dus geen extra query voor bakkerijen zonder bonnen.
    """
    from vouchers.models import GiftVoucherMutation

    # tenant-unscoped: correlated subquery op payment_id=OuterRef; volgt de al gescoopte payments.
    tarief = GiftVoucherMutation.objects.filter(
        payment_id=OuterRef("pk"), kind=GiftVoucherMutation.Kind.REDEEM
    ).values("voucher__vat_rate")[:1]
    return payments.annotate(bon_tarief=Subquery(tarief))


def trek_bondeel_af(
    lines: list[OrderLine],
    bedrag: Decimal,
    rate: Decimal,
    category_agg: dict[str, dict[str, Any]],
    ledger_cat_by_line: dict[int, str],
    verbruikt: dict[int, Decimal] | None = None,
) -> tuple[str, Decimal, Decimal]:
    """Haal ``bedrag`` (incl. btw) van de regels van ``rate`` af.

    ``verbruikt`` onthoudt per regel (``id(line)``) wat eerdere bonnen op dezelfde bestelling
    er al van af haalden; geef voor alle bonnen van één bestelling hetzelfde dict mee.

    Geeft (tarief-sleutel zoals de dagomzet hem gebruikt, grondslag, btw) terug. Past het bedrag
    niet op de regels van het tarief, dan gaat alleen af wat past en komt er een melding
    (zie de moduledocstring); er komt dan geen fout.
    """
    if verbruikt is None:
        verbruikt = {}
    van_tarief = sorted(
        (ln for ln in lines if _rate(ln) == rate),
        key=lambda ln: (-_incl(ln), ln.pk or 0),
    )
    delen: list[tuple[OrderLine, Decimal]] = []
    rest = bedrag
    for line in van_tarief:
        if rest <= 0:
            break
        vrij = _incl(line) - verbruikt.get(id(line), _ZERO)
        deel = min(rest, vrij)
        if deel > 0:
            delen.append((line, deel))
            verbruikt[id(line)] = verbruikt.get(id(line), _ZERO) + deel
            rest -= deel
    if rest > 0:
        order_id = lines[0].order_id if lines else None
        logger.error(
            "dagomzet: enkelvoudige bon van %s op bestelling %s past niet op de regels van "
            "tarief %s (%s te veel); alleen het passende deel is afgetrokken",
            bedrag,
            order_id,
            rate,
            rest,
        )
    if not delen:
        return str(rate), _ZERO, _ZERO
    af = bedrag - rest
    btw = vat_from_incl(af, rate)
    btw_per_deel = allocate_pro_rata(btw, [deel for _, deel in delen])
    rate_key = str(_rate(delen[0][0]))
    for (line, deel), deel_btw in zip(delen, btw_per_deel, strict=True):
        cat = category_agg[ledger_cat_by_line[id(line)]]
        cat["excl_vat"] -= deel - deel_btw
        cat["base_by_rate"][rate_key] -= deel - deel_btw
        cat["tax"] -= deel_btw
    return rate_key, af - btw, btw


def trek_bondelen_af(
    lines: list[OrderLine],
    bonnen: list[tuple[Decimal, Decimal]],
    category_agg: dict[str, dict[str, Any]],
    ledger_cat_by_line: dict[int, str],
    per_tarief: tuple[dict[str, Decimal], dict[str, Decimal]],
) -> tuple[Decimal, Decimal]:
    """Alle enkelvoudige bondelen van één bestelling: ``trek_bondeel_af`` per (tarief, bedrag).

    Werkt de grondslag en btw per tarief (``per_tarief``) bij en geeft de totale (grondslag,
    btw) terug die van de bestelling af gaat.
    """
    base_by_rate, vat_by_rate = per_tarief
    base_totaal, vat_totaal = _ZERO, _ZERO
    verbruikt: dict[int, Decimal] = {}
    for tarief, bedrag in bonnen:
        key, base, vat = trek_bondeel_af(
            lines, bedrag, tarief, category_agg, ledger_cat_by_line, verbruikt
        )
        base_by_rate[key] -= base
        vat_by_rate[key] -= vat
        base_totaal += base
        vat_totaal += vat
    return base_totaal, vat_totaal


def alleen_met_bon_betaald(
    order_id: int, bonnen_per_order: dict[int, list[tuple[Decimal, Decimal]]], rest: Decimal
) -> bool:
    """Helemaal met enkelvoudige bonnen betaald: geen ontvangst, ook geen regel van nul."""
    return order_id in bonnen_per_order and rest == _ZERO


def _rate(line: OrderLine) -> Decimal:
    from orders.services.order_vat import resolve_order_line_rate

    return resolve_order_line_rate(line)


def _incl(line: OrderLine) -> Decimal:
    return (line.total_price or _ZERO) + (line.total_tax or _ZERO)
