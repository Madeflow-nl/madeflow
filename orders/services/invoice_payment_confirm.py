"""Bevestig dat een factuur echt betaald is, en zet dat één-richting vast.

Eén gedeelde plek voor de betaald-logica: de Mollie invoice-webhook (push, geval A) en
het herstel-commando `reconcile_invoice_payments` (pull, COMMIT_2) leunen er allebei op.
Sinds de bitcoin-betaalpagina hoort `confirm_invoice_paid_from_bitcoin` hier ook thuis:
zelfde one-way, idempotente vastlegging, alleen een ander geld-signaal.

Waarheids-contract van `confirm_invoice_paid_from_mollie`:
- `is_paid` volgt een echt geld-signaal en is **one-way**: deze functie zet `open -> betaald`,
  nooit terug. Een al-betaalde factuur wordt nooit opnieuw gemuteerd (idempotent).
- Betaald wordt bepaald via het echte `paidAt`-veld van de Mollie payment-link, **nooit** via
  een (niet-bestaand) `status`-veld.
- **Fail-closed**: ontbrekende API-key, een Mollie/HTTP-fout, of een payment-link zonder
  `paidAt` laten de factuur onbetaald. Bij twijfel: niet betaald.
- Bij betaald wordt naast `is_paid`/`paid_at` ook de boekhoud-betaling gevlagd
  (`flag_payment_pending`), zodat het bestaande achtergrond-command de betaling
  naar Moneybird doorzet. Deze functie doet zelf geen externe boekhoud-call.
- Tenant-isolatie: de Mollie-call gebruikt uitsluitend `invoice.tenant.mollie_api_key`;
  nooit een terugval op `settings.MOLLIE_API_KEY` of een andere tenant-key.

Waarheids-contract van `confirm_invoice_paid_from_bitcoin`:
- Zelfde one-way regel: `open -> betaald`, nooit terug, idempotent.
- Het geld-signaal is hier al vastgesteld door `process_btcpay_invoice` (server-side
  herverificatie op de BTCPay-node). Deze functie doet zelf geen externe call en
  vertrouwt dus op die ene bron; hem los aanroepen zonder settle-pad hoort niet.
- Een al betaalde factuur (bv. handmatig afgevinkt terwijl de klant toch bitcoin
  stuurde) wordt niet gemuteerd maar luid gelogd: het geld is binnen, de bakker moet
  ernaar kijken (spiegel van `order_paid_after_cancellation`).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from orders.services.accounting_payment_sync import flag_payment_pending

if TYPE_CHECKING:
    from datetime import datetime

    from orders.models import Invoice

logger = logging.getLogger(__name__)


def confirm_invoice_paid_from_mollie(invoice: Invoice) -> str:
    """Markeer `invoice` als betaald als de Mollie payment-link een `paidAt` heeft.

    Returnt een status-string (geen exceptions naar de caller voor Mollie/HTTP-fouten):
    `already_paid` (al betaald, niets gedaan), `no_key` (geen API-key, fail-closed),
    `not_paid` (link nog niet betaald), `paid` (zojuist op betaald gezet), of `error`
    (Mollie/HTTP-fout, fail-closed niet betaald). Zie het module-waarheids-contract.
    """
    if invoice.is_paid:
        return "already_paid"

    api_key = getattr(invoice.tenant, "mollie_api_key", "") or ""
    if not api_key:
        logger.warning(
            "invoice_confirm_no_api_key",
            extra={"invoice_number": invoice.invoice_number},
        )
        return "no_key"

    plink_id = invoice.mollie_payment_link_id
    if not plink_id:
        # Geen betaallink om op te bevragen -> fail-closed, niet betaald.
        logger.warning(
            "invoice_confirm_no_payment_link",
            extra={"invoice_number": invoice.invoice_number},
        )
        return "error"

    try:
        from mollie.api.client import Client as MollieClient

        client = MollieClient()
        client.set_api_key(api_key)
        payment_link = client.payment_links.get(plink_id)
        paid_at_raw = payment_link.get("paidAt")
    except Exception:
        logger.exception(
            "invoice_confirm_mollie_error",
            extra={"invoice_number": invoice.invoice_number},
        )
        return "error"

    if not paid_at_raw:
        logger.info(
            "invoice_confirm_not_paid",
            extra={"invoice_number": invoice.invoice_number},
        )
        return "not_paid"

    paid_at = parse_datetime(paid_at_raw)
    if paid_at is None:
        # Onverwachte vorm: val terug op nu i.p.v. de betaling te verliezen, maar log het.
        logger.warning(
            "invoice_confirm_paidat_unparseable",
            extra={"invoice_number": invoice.invoice_number, "paid_at_raw": paid_at_raw},
        )
        paid_at = timezone.now()

    # audit: geen gebruikersactie - getriggerd door Mollie-webhook/herstel-commando, geen mens
    invoice.is_paid = True
    invoice.paid_at = paid_at
    invoice.save(update_fields=["is_paid", "paid_at", "updated_at"])
    if invoice.aanvulling_op_id is not None:
        # Aanvullende factuur: het geld als betaling vastleggen, zodat de kassa het ziet.
        from orders.services.aanvullende_factuur import registreer_linkbetaling

        registreer_linkbetaling(invoice)

    # Vlag de boekhoud-betaling (geen externe call hier; het achtergrond-command zet door).
    flag_payment_pending(invoice)

    logger.info(
        "invoice_confirm_paid",
        extra={"invoice_number": invoice.invoice_number},
    )
    return "paid"


def confirm_invoice_paid_from_bitcoin(invoice: Invoice, *, paid_at: datetime | None = None) -> str:
    """Markeer `invoice` als betaald na een settled bitcoin-betaling.

    Aangeroepen vanuit `process_btcpay_invoice`, dat de invoice al server-side
    heeft herverifieerd. Returnt `already_paid` (niets gedaan) of `paid`.
    Zie het module-waarheids-contract.
    """
    if invoice.is_paid:
        # Geld is binnen op een factuur die al als betaald geboekt stond: niet
        # muteren (dubbele boeking), wel luid melden zodat de bakker terugbetaalt
        # of de handmatige afvinking corrigeert.
        logger.error(
            "invoice_paid_after_already_paid",
            extra={"invoice_number": invoice.invoice_number, "invoice_id": invoice.pk},
        )
        return "already_paid"

    # audit: geen gebruikersactie - getriggerd door de BTCPay-webhook/reconciliatie
    invoice.is_paid = True
    invoice.paid_at = paid_at or timezone.now()
    invoice.save(update_fields=["is_paid", "paid_at", "updated_at"])

    # Vlag de boekhoud-betaling (geen externe call hier; het achtergrond-command zet door).
    flag_payment_pending(invoice)

    logger.info(
        "invoice_confirm_paid_bitcoin",
        extra={"invoice_number": invoice.invoice_number},
    )
    return "paid"


def confirm_invoice_paid_from_mandate(invoice: Invoice, *, paid_at: datetime | None = None) -> str:
    """Markeer `invoice` als betaald na een geslaagde automatische incasso.

    Zuster van ``confirm_invoice_paid_from_bitcoin``: zelfde boekhoud-sync,
    andere herkomst. Aangeroepen vanuit de webhook-afhandeling van een
    incasso-betaling, die de status al bij Mollie heeft geverifieerd. Returnt
    ``already_paid`` (niets gedaan) of ``paid``.
    """
    if invoice.is_paid:
        logger.error(
            "invoice_paid_after_already_paid",
            extra={"invoice_number": invoice.invoice_number, "invoice_id": invoice.pk},
        )
        return "already_paid"

    # audit: geen gebruikersactie - getriggerd door de Mollie-webhook van de incasso
    invoice.is_paid = True
    invoice.paid_at = paid_at or timezone.now()
    invoice.save(update_fields=["is_paid", "paid_at", "updated_at"])

    flag_payment_pending(invoice)

    logger.info(
        "invoice_confirm_paid_direct_debit",
        extra={"invoice_number": invoice.invoice_number},
    )
    return "paid"


def reopen_invoice_after_chargeback(invoice: Invoice) -> str:
    """Zet een teruggeboekte factuur terug op open.

    Waarheids-contract: alleen een factuur die op betaald staat wordt
    teruggezet; ``is_paid`` weer False, ``paid_at`` leeg, en de boekhoud-sync
    krijgt hetzelfde signaal als bij een gewone statuswijziging. De factuur komt
    daarmee terug in de herinnerings-ladder, want er is geen geld.
    """
    if not invoice.is_paid:
        return "not_paid"

    # audit: geen gebruikersactie - getriggerd door een chargeback bij Mollie
    invoice.is_paid = False
    invoice.paid_at = None
    invoice.save(update_fields=["is_paid", "paid_at", "updated_at"])

    # Een al vastgelegde ontvangst krijgt een tegenboeking (Exact, keuze eigenaar 30 nov, 1a).
    from orders.services.invoice_receipts import record_chargeback

    record_chargeback(invoice)
    flag_payment_pending(invoice)

    logger.warning(
        "invoice_reopened_after_chargeback",
        extra={"invoice_number": invoice.invoice_number},
    )
    return "reopened"
