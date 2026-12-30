"""Verlaging op een gefactureerde bestelling: automatisch een creditfactuur.

Verlaagt een klant in de webshop een bestelling waar al een (betaalde) factuur van is,
dan maakt MadeFlow zelf de creditfactuur voor de stuks die eraf gingen, boekt en mailt
hem en stort via Mollie terug. Kan het geld niet via Mollie terug, dan krijgt de bakker
een melding om het zelf over te maken (productowner 1a, 19 dec 2026). Zie
``docs/features/aanvullende-factuur.md``.

Fail-closed: geen credit maar een melding als de factuur nog open staat (een credit
verlaagt het openstaande bedrag, de herinneringen en de betaallink niet), als de wijziging
ook iets toevoegt, of als de stuks niet op de facturen te vinden zijn.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Q

from core.logging import get_logger
from orders.services.aanvullende_factuur import Sleutel, _sleutel, meld, vergelijk

if TYPE_CHECKING:
    from orders.models import Invoice, Order

logger = get_logger(__name__)

SOORT = "verlaging_na_factuur"
SOORT_TERUG = "verlaging_zelf_terugbetalen"

Correcties = list[dict[str, int]]


class _Melding(Exception):
    """De verlaging kan niet automatisch; de reden gaat naar de bakker."""


def crediteer_verlaging(order: Order) -> list[Invoice]:
    """Crediteer wat de klant minder bestelt dan gefactureerd is; returnt de creditfacturen.

    Draait na ``maak_aanvullende_factuur`` (die niets maakte) in ``na_klantwijziging``.
    De creditfacturen staan vast (eigen transactie, lock op het origineel) vóór de
    Mollie-call; een fout daarna breekt niets, de bakker krijgt dan een melding.
    """
    # audit: geen gebruikersactie - vervolg op de klantwijziging; activity log hieronder
    from orders.models import Invoice

    try:
        with transaction.atomic():
            Invoice.objects.select_for_update().get(pk=order.invoice_id, tenant_id=order.tenant_id)
            credits = [_maak(f, c, order) for f, c in _plan(order)]
    except _Melding as melding:
        _meld_verlaging(order, str(melding))
        return []
    except Exception as exc:
        logger.exception("verlaging_credit_mislukt", order_number=order.order_number)
        _meld_verlaging(order, f"de creditfactuur kon niet worden gemaakt ({exc})")
        return []
    for credit in credits:
        _rond_af(credit, order)
    return credits


def _plan(order: Order) -> list[tuple[Invoice, Correcties]]:
    """Per factuur de correcties (``line_index``, ``new_quantity``) voor de verlaging.

    Stuks gaan eerst van de nieuwste aanvulling af, dan van het origineel. Leeg als er
    niets minder besteld is. Raises ``_Melding`` als het niet automatisch kan.
    """
    vergelijking = vergelijk(order)
    if vergelijking is None or vergelijking.netto >= 0:
        return []
    _weiger_verlaging(vergelijking.regels)
    origineel = vergelijking.origineel
    facturen = [*origineel.aanvullingen.order_by("-pk"), origineel]
    if _eerder_teruggegeven(order, facturen):
        raise _Melding(
            "er is al eerder geld teruggegeven (eigen creditfactuur of terugstorting); "
            "kijk zelf wat er nog terug moet"
        )
    plan: dict[int, tuple[Invoice, Correcties]] = {}
    for sleutel, stuks in vergelijking.stuks.items():
        if _verdeel(sleutel, -stuks, facturen, plan):
            raise _Melding(f"{sleutel[1]} staat niet (meer) op de factuur om te crediteren")
    open_ = [f.invoice_number for f, _c in plan.values() if not f.is_paid]
    if open_:
        raise _Melding(
            f"factuur {', '.join(open_)} is nog niet betaald; pas het bedrag aan "
            "voordat de klant betaalt"
        )
    return list(plan.values())


def _weiger_verlaging(regels: list[dict[str, Any]]) -> None:
    """Komt er bij de verlaging ook iets bij, dan kan een creditfactuur het niet dekken."""
    erbij = [r for r in regels if int(r.get("quantity") or 0) > 0]
    if erbij and all(r.get("is_shipping") for r in erbij):
        raise _Melding("de verzendkosten kwamen terug (onder de grens voor gratis verzending)")
    if erbij:
        raise _Melding("de klant verving producten en het totaal ging omlaag")


def _verdeel(
    sleutel: Sleutel,
    nodig: int,
    facturen: list[Invoice],
    plan: dict[int, tuple[Invoice, Correcties]],
) -> int:
    """Zet ``nodig`` stuks van ``sleutel`` in het plan; returnt wat niet te vinden was."""
    from orders.services.credit_note_service import credited_quantity

    for factuur in facturen:
        for idx, item in enumerate(factuur.line_items or []):
            if nodig == 0:
                return 0
            if item.get("type") == "order_header" or _sleutel(item) != sleutel:
                continue
            aantal = int(item.get("quantity") or 0)
            eraf = min(nodig, aantal - credited_quantity(factuur, idx))
            if eraf <= 0:
                continue
            plan.setdefault(factuur.pk, (factuur, []))[1].append(
                {"line_index": idx, "new_quantity": aantal - eraf}
            )
            nodig -= eraf
    return nodig


def _eerder_teruggegeven(order: Order, facturen: list[Invoice]) -> bool:
    """Gaf de bakker al geld terug buiten de klantverlagingen om? Dan niet automatisch.

    Een eigen creditfactuur telt niet mee in wat gefactureerd is (die gaat over levering),
    dus de verlaging zou dat geld nog eens terugstorten (koude blik 19 dec 2026, H1).
    Een losse terugstorting (kassa, Mollie-dashboard) evenzo. Fail-closed: melding.
    """
    from orders.models import Invoice
    from payments.models import Payment, Refund

    pks = [f.pk for f in facturen]
    if Invoice.objects.filter(
        tenant_id=order.tenant_id,
        is_credit_note=True,
        bij_klantverlaging=False,
        credit_for_id__in=pks,
    ).exists():
        return True
    # tenant-unscoped: gescoopt via de tenant-gebonden order en facturen
    betalingen = Payment.objects.filter(Q(order_id=order.pk) | Q(invoice_id__in=pks))
    return (
        Refund.objects.filter(payment__in=betalingen, credit_note__isnull=True)
        .exclude(status__in=(Refund.STATUS_FAILED, Refund.STATUS_CANCELED))
        .exists()
    )


def _maak(factuur: Invoice, correcties: Correcties, order: Order) -> Invoice:
    from orders.services.credit_note_service import create_credit_note

    namen = ", ".join(
        f"{factuur.line_items[c['line_index']].get('product_name')} "
        f"-{int(factuur.line_items[c['line_index']].get('quantity') or 0) - c['new_quantity']}"
        for c in correcties
    )
    # Het nieuwe totaal maakt de reden per verlaging uniek: twee keer "Stol -1" na elkaar
    # is anders voor ``_reject_duplicate`` een dubbel ingediende creditfactuur.
    reden = (
        f"Bestelling {order.order_number} verlaagd door de klant ({namen}); "
        f"nieuw totaal {_euro(order.total)}"
    )
    credit = create_credit_note(factuur, correcties, reason=reden)
    credit.bij_klantverlaging = True
    credit.save(update_fields=["bij_klantverlaging"])
    return credit


def _rond_af(credit: Invoice, order: Order) -> None:
    """Boeken, terugstorten, mailen; geen Mollie-route = de bakker maakt zelf over."""
    from core.services.activity_log import log_activity
    from orders.services.credit_refund_service import book_credit_note, start_credit_refund
    from orders.services.credit_refund_text import mail_credit_note

    bedrag = abs(credit.total_incl_vat)
    log_activity(
        tenant=order.tenant,
        actor=None,
        action="credit_note_created",
        target_type="invoice",
        target_id=credit.pk,
        target_label=credit.invoice_number,
        changes={
            "credit_for": getattr(credit.credit_for, "invoice_number", ""),
            "bron": "verlaging",
        },
    )
    try:
        book_credit_note(credit)
    except Exception:
        logger.exception("verlaging_credit_boeken_mislukt", credit=credit.invoice_number)
    try:
        route = start_credit_refund(credit)
    except Exception:
        logger.exception("verlaging_credit_terugstorten_mislukt", credit=credit.invoice_number)
        route = None
    mail_credit_note(credit)
    if route is None or not route.is_mollie:
        reden = f" ({route.reason})" if route is not None and route.reason else ""
        meld(
            order,
            SOORT_TERUG,
            f"{_euro(bedrag)} terugbetalen aan de klant ({order.order_number})",
            f"De klant verlaagde {order.order_number}. Creditfactuur {credit.invoice_number} "
            f"is gemaakt en gemaild, maar het geld kan niet automatisch terug{reden}. "
            f"Maak {_euro(bedrag)} zelf over en zet de creditfactuur op terugbetaald.",
        )
    logger.info(
        "verlaging_credit_gemaakt",
        order_number=order.order_number,
        credit=credit.invoice_number,
        bedrag=str(bedrag),
        mollie=bool(route and route.is_mollie),
    )


def _euro(bedrag: Decimal) -> str:
    return "€ " + f"{bedrag:.2f}".replace(".", ",")


def _meld_verlaging(order: Order, reden: str) -> None:
    meld(
        order,
        SOORT,
        f"Factuur hoger dan de bestelling ({order.order_number})",
        f"De klant verlaagde {order.order_number}, waar al een factuur van is. Er is geen "
        f"automatische creditfactuur gemaakt: {reden}. Maak zelf de creditfactuur of pas "
        "de factuur aan.",
    )
