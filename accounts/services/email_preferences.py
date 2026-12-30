"""Service-laag voor e-mailvoorkeuren: afmelden per mailsoort.

ADR-0002 laag 2: ook callers die de buitendeur-Form overslaan worden hier
fail-closed afgehandeld. De rotatie van het token bij e-mailadres-wijziging
zit bewust NIET hier maar in ``Customer.save()`` (chokepoint); zie
docs/features/email-voorkeuren.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core import signing
from django.db import transaction
from django.utils.functional import Promise
from django.utils.translation import pgettext_lazy

from accounts.utils import account_for_customer
from customers.services.newsletter_consent import (
    MAILBOX_PROOF_SALT,
    MailboxContext,
    unsubscribe_newsletter,
)

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from customers.models import Customer

# Mailsoorten waarvoor een klant zich via de afmeldpagina kan uitschrijven.
# Eén bron voor zowel de Form-choices (buitendeur) als de copy-labels op de
# bevestigpagina.
# Meervoud zonder lidwoord, zodat het in "Afmelden voor %(soort)s?" past (29T014).
SOORT_LABELS: dict[str, Promise] = {
    "bak": pgettext_lazy("mailsoort", "bakherinneringen"),
    "review": pgettext_lazy("mailsoort", "reviewverzoeken"),
    "bestelherinnering": pgettext_lazy("mailsoort", "bestelherinneringen"),
    "maandbericht": pgettext_lazy("mailsoort", "maandberichten over de bakkerij"),
}


class UnsubscribeNotPossible(Exception):
    """Afmelding kan niet worden uitgevoerd (bv. bestelherinnering zonder account)."""


@transaction.atomic
def unsubscribe(customer: Customer, soort: str) -> None:
    """Zet de gekozen mailsoort uit voor deze klant. Fail-closed.

    Onbekende soort -> ``ValueError`` (de buitendeur-Form hoort dit al te weren).
    Bestelherinnering zonder account -> ``UnsubscribeNotPossible``, geen save.
    """
    if soort == "bak":
        customer.baking_reminder_enabled = False
        customer.save(update_fields=["baking_reminder_enabled"])
    elif soort == "review":
        customer.review_request_enabled = False
        customer.save(update_fields=["review_request_enabled"])
    elif soort == "maandbericht":
        proof = MailboxContext(
            signing.dumps(
                {
                    "scope": "newsletter-unsubscribe",
                    "tenant": customer.tenant_id,
                    "email": customer.email,
                },
                salt=f"{MAILBOX_PROOF_SALT}.unsubscribe",
            )
        )
        unsubscribe_newsletter(customer.tenant, proof, source="customer-link")
        customer.monthly_update_enabled = False
    elif soort == "bestelherinnering":
        account = account_for_customer(customer)
        if account is None:
            raise UnsubscribeNotPossible("geen account voor bestelherinnering")
        account.reminder_days = []
        account.save(update_fields=["reminder_days"])
    else:
        raise ValueError(f"onbekende mailsoort: {soort!r}")


def update_email_preferences(
    account: CustomerAccount,
    *,
    reminder_days: list[int],
    baking_reminder_enabled: bool,
    review_request_enabled: bool,
) -> None:
    """Schrijf alle drie de e-mailvoorkeuren in één keer (instellingen-pagina).

    Fail-closed vangnet (ADR-0002 regel 2): herhaalt de dagen-validatie ook hier,
    voor callers die de serializer-buitendeur overslaan. De toggles gaan op de
    Customer met een gericht ``update_fields`` zónder ``email`` - zo blijft de
    token-rotatie in ``Customer.save()`` ongemoeid (zie de feature-doc).
    """
    for dag in reminder_days:
        if not isinstance(dag, int) or dag < 0 or dag > 6:
            raise ValueError(f"ongeldige weekdag: {dag!r}")

    account.reminder_days = reminder_days
    account.save(update_fields=["reminder_days"])

    customer = account.customer
    customer.baking_reminder_enabled = baking_reminder_enabled
    customer.review_request_enabled = review_request_enabled
    customer.save(update_fields=["baking_reminder_enabled", "review_request_enabled"])


def set_customer_mail_toggles(
    customer: Customer,
    *,
    baking_reminder_enabled: bool,
    review_request_enabled: bool,
) -> None:
    """Zet alleen de twee Customer-mailtoggles (backoffice-klantkaart, geen account nodig).

    ``update_fields`` zonder ``email`` -> de token-rotatie in ``Customer.save()``
    blijft ongemoeid (zie de feature-doc).
    """
    customer.baking_reminder_enabled = baking_reminder_enabled
    customer.review_request_enabled = review_request_enabled
    customer.save(update_fields=["baking_reminder_enabled", "review_request_enabled"])
