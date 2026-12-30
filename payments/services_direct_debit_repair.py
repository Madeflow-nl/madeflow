"""Herstel van een terugboeking die er nooit was.

Op 6 okt 2026 las ``_has_chargeback`` elke geslaagde incasso als teruggeboekt
(zie de docstring daar). Gevolg per betaling: de factuur bleef open en de
machtiging kwam op ``charged_back``, terwijl Mollie het geld gewoon had. Dit
herstel zet die toestand terug, maar alleen als Mollie zelf bevestigt dat er
betaald is en dat er niets is teruggeboekt.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.logging import get_logger

logger = get_logger(__name__)

REPAIR_DONE = "hersteld"
REPAIR_WOULD = "zou_herstellen"
REPAIR_NOT_PAID = "niet_betaald_bij_mollie"
REPAIR_REAL_CHARGEBACK = "echte_terugboeking"
REPAIR_NO_MANDATE = "geen_teruggeboekte_machtiging"
REPAIR_OPEN_MANDATE = "klant_heeft_al_lopende_machtiging"


def repair_false_chargeback(payment: Any, mollie_payment: Any, *, dry_run: bool = False) -> str:
    """Zet een onterecht teruggeboekte incasso terug op betaald.

    Waarheids-contract (fail-closed, elke twijfel = niets doen):
    - ``mollie_payment`` is VERS bij Mollie opgehaald; status moet ``paid`` zijn
      en ``has_chargebacks()`` False, anders gebeurt er niets;
    - de machtiging van deze betaling moet op ``charged_back`` staan, en de
      klant mag geen andere lopende machtiging hebben (partial unique);
    - dan: factuur op betaald met het betaalmoment van Mollie (zelfde
      boekhoud-sync als de webhook) en de machtiging weer op ``valid``.
    ``dry_run`` doet alle controles en schrijft niets. Idempotent: een tweede
    ronde vindt geen teruggeboekte machtiging meer.
    """
    from orders.services.invoice_payment_confirm import confirm_invoice_paid_from_mandate
    from payments.models import DirectDebitMandate
    from payments.services_direct_debit import _mandate_for_payment

    if str(getattr(mollie_payment, "status", "")) != "paid":
        return REPAIR_NOT_PAID
    if mollie_payment.has_chargebacks():
        return REPAIR_REAL_CHARGEBACK

    mandate = _mandate_for_payment(payment, mollie_payment)
    if mandate is None or mandate.status != DirectDebitMandate.STATUS_CHARGED_BACK:
        return REPAIR_NO_MANDATE
    lopend = (
        DirectDebitMandate.objects.filter(
            tenant=mandate.tenant,
            customer=mandate.customer,
            status__in=DirectDebitMandate.OPEN_STATUSES,
        )
        .exclude(pk=mandate.pk)
        .exists()
    )
    if lopend:
        return REPAIR_OPEN_MANDATE
    if dry_run:
        return REPAIR_WOULD

    paid_at = parse_datetime(str(getattr(mollie_payment, "paid_at", "") or ""))
    with transaction.atomic():
        # audit: geen gebruikersactie - eenmalig herstel na de chargeback-bug van 6 okt 2026
        confirm_invoice_paid_from_mandate(payment.invoice, paid_at=paid_at or timezone.now())
        mandate.status = DirectDebitMandate.STATUS_VALID
        mandate.last_failure_at = None
        mandate.last_failure_reason = ""
        mandate.save(
            update_fields=["status", "last_failure_at", "last_failure_reason", "updated_at"]
        )
    logger.warning(
        "direct_debit_false_chargeback_repaired",
        extra={"payment_id": payment.pk, "mandate_id": mandate.pk},
    )
    return REPAIR_DONE
