"""Hoe vaak de klant betaalt, in klantwoorden (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_07).

Vijf mails zeiden hard "1x per maand", terwijl een rekening-klant ook wekelijks of
tweewekelijks gefactureerd kan worden (`CustomerAccount.invoice_frequency`). Eén
bron; de templates zetten het ritme in een hele zin met placeholder (ADR-0010).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils import translation
from django.utils.translation import gettext, gettext_noop

if TYPE_CHECKING:
    from customers.models import Customer

_RITME = {
    "weekly": gettext_noop("1x per week"),
    "biweekly": gettext_noop("1x per twee weken"),
    "monthly": gettext_noop("1x per maand"),
}


def factuurritme(customer: Customer | None, *, incasso: bool) -> str:
    """ "1x per week", "1x per twee weken" of "1x per maand"; leeg als het niet vaststaat.

    Contract: incasso is altijd "1x per maand": het incasso-pad zet het account bij
    de bevestiging op maandelijks (`mandate.ensure_customer_account_for_mandate`), ook
    als het account nu nog een ander ritme heeft (koude blik 4 okt, bevinding D). Op
    rekening: het ritme van het account (`invoice_frequency`); handmatig, onbekend of
    geen account geeft leeg, zodat de mail de zin weglaat en nooit een verzonnen
    ritme belooft (fail-closed). Eén query (account), alleen op rekening.
    """
    if incasso:
        return _RITME["monthly"]
    from accounts.utils import account_for_customer

    account = account_for_customer(customer) if customer is not None else None
    if account is None:
        return ""
    return _RITME.get(account.invoice_frequency, "")


def factuurritme_taal(customer: Customer | None, *, incasso: bool) -> str:
    """`factuurritme` in de presentatietaal van de mail (78T006); NL ongewijzigd.

    Alleen voor zinnen die zelf al in de mailtaal staan ("Je betaalt %(ritme)s via
    automatische incasso."); de NL-mailzinnen lezen tot hun eigen batch `factuurritme`.
    """
    from notifications.email_queue.render_language import huidige_presentatietaal

    ritme = factuurritme(customer, incasso=incasso)
    if not ritme:
        return ""
    with translation.override(huidige_presentatietaal()):
        return gettext(ritme)
