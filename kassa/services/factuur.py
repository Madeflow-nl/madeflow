"""Kassa: een factuur sturen voor een afgeronde order (Geschiedenis-knop).

Een klant aan de balie vraagt achteraf om een factuur (stichting, bedrijf). De
medewerker vult e-mail, naam en adres aan; de service zet die op de order, maakt
de factuur via de gedeelde engine en mailt hem. Is de order al betaald, dan staat
de factuur direct op betaald zonder betaallink (``invoice_service``).

Fail-closed vangnet (ADR-0002 regel 2): dezelfde regels als de
``FactuurSturenSerializer`` staan hier nog een keer.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils.translation import gettext

from core.constants import ORDER_STATUS_COMPLETED
from core.email_fields import validate_no_idn_domain
from core.exceptions import InvoiceValidationError
from core.services.activity_log import log_activity
from orders.models import Order

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant
    from orders.models import Invoice


@dataclass(frozen=True)
class FactuurResultaat:
    invoice: Invoice
    verstuurd: bool
    nieuw: bool


def factuur_gegevens(*, tenant: Tenant, order_id: int) -> dict[str, Any]:
    """Voorinvulling voor de sheet, of de bestaande factuur als die er al is."""
    # audit: geen gebruikersactie - alleen lezen
    from orders.services.invoice_service import betalingen_dekken

    order = _order(tenant, order_id)
    klant = order.customer
    invoice = order.invoice
    if invoice is not None:
        # Een open aanvullende factuur (bijbestelling na de factuur) is nog te betalen.
        aanvullingen = list(invoice.aanvullingen.all())
        te_betalen = invoice.total_incl_vat + sum(
            (a.total_incl_vat for a in aanvullingen), Decimal("0")
        )
        is_betaald = (
            invoice.is_paid and all(a.is_paid for a in aanvullingen)
        ) or betalingen_dekken(list(invoice.orders.all()), te_betalen)
    else:
        is_betaald = betalingen_dekken([order], order.total_incl_vat)
    # Een balieklant (systeemklant) krijgt bij elke kassaverkoop zijn eigen naam en
    # gegevens als billing-default ("Toonbankverkoop"); die mogen nooit als
    # voorinvulling op een factuur belanden.
    if klant is None or klant.is_system:
        email = naam = ""
    else:
        email = order.billing_email or klant.email or ""
        naam = order.billing_company or order.billing_name or klant.name or ""
    return {
        "order_id": order.pk,
        "order_number": order.order_number or "",
        "total": f"{order.total_incl_vat:.2f}",
        "is_betaald": is_betaald,
        "invoice_number": invoice.invoice_number if invoice else "",
        "invoice_email": (invoice.recipient_snapshot or {}).get("email", "") if invoice else "",
        "email": email,
        "naam": naam,
        "adres": order.billing_address_1 or "",
        "postcode": order.billing_postcode or "",
        "plaats": order.billing_city or "",
    }


def stuur_factuur(
    *,
    tenant: Tenant,
    order_id: int,
    email: str,
    naam: str,
    adres: str = "",
    postcode: str = "",
    plaats: str = "",
    actor: User | None = None,
) -> FactuurResultaat:
    """Maak (zo nodig) de factuur van een afgeronde order en mail hem.

    Bestaat de factuur al, dan wordt hij opnieuw verstuurd naar het adres op de
    factuur; de ingevulde gegevens veranderen een bestaande factuur nooit.

    Raises ``ValueError`` bij een onbekende, niet-afgeronde of gesplitste order,
    of een ongeldig e-mailadres.
    """
    from orders.services.invoice_email import send_invoice_email
    from orders.services.invoice_service import (
        create_invoice_for_order,
        markeer_voldaan_door_betalingen,
    )

    email = (email or "").strip()
    naam = (naam or "").strip()
    nieuw = False
    with transaction.atomic():
        order = _order(tenant, order_id, lock=True)
        invoice = order.invoice
        if invoice is None:
            _check_email(email)
            if not naam:
                raise ValueError(gettext("Naam of bedrijf is verplicht."))
            _zet_factuurgegevens(order, email, naam, adres, postcode, plaats)
            try:
                invoice = create_invoice_for_order(order, tenant, actor=actor)
            except InvoiceValidationError as exc:
                raise ValueError(str(exc)) from exc
            nieuw = True
        else:
            # Opnieuw sturen: een open factuur van een inmiddels volledig betaalde
            # order eerst op betaald, anders gaat er een betaallink mee.
            markeer_voldaan_door_betalingen(invoice, list(invoice.orders.all()))

    verstuurd = send_invoice_email(invoice)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="invoice_sent" if verstuurd else "invoice_send_failed",
        target_type="invoice",
        target_id=invoice.pk,
        target_label=invoice.invoice_number,
        changes={"bron": "kassa", "order": order.order_number, "nieuw": nieuw},
    )
    return FactuurResultaat(invoice=invoice, verstuurd=verstuurd, nieuw=nieuw)


def _order(tenant: Tenant, order_id: int, *, lock: bool = False) -> Order:
    qs = Order.objects.for_tenant(tenant).select_related("customer", "invoice")
    if lock:
        qs = qs.select_for_update(of=("self",))
    order: Order | None = qs.filter(pk=order_id).first()
    if order is None:
        raise ValueError(gettext("Bestelling niet gevonden."))
    if order.status != ORDER_STATUS_COMPLETED:
        raise ValueError(gettext("Alleen een afgeronde bestelling krijgt een factuur."))
    if order.is_split_parent:
        raise ValueError(gettext("Factureer de deelbestellingen, niet de gesplitste bestelling."))
    if order.paid_via_split_parent:
        # Betaald via de moeder-order, zonder eigen Payment: de factuur zou open
        # blijven en de omzet dubbel tellen. Dat hoort in de backoffice.
        raise ValueError(
            gettext(
                "Deze deelbestelling is via de hoofdbestelling betaald; factureer in de backoffice."
            )
        )
    return order


def _check_email(email: str) -> None:
    try:
        validate_email(email)
        validate_no_idn_domain(email)
    except DjangoValidationError as exc:
        raise ValueError(gettext("Geen geldig e-mailadres.")) from exc


def _zet_factuurgegevens(
    order: Order, email: str, naam: str, adres: str, postcode: str, plaats: str
) -> None:
    """Factuurgegevens op de order; die zijn de bron van de factuur-snapshot."""
    order.billing_email = email
    order.billing_company = naam
    # Een balieklant (systeemklant) heeft geen eigen naam: zonder billing_name viel
    # de factuur terug op de naam van de systeemklant. Gelijk aan het bedrijf wordt
    # de persoon in de snapshot weggelaten (dedup in _build_recipient_snapshot).
    if order.customer is None or order.customer.is_system:
        order.billing_name = naam
    order.billing_address_1 = (adres or "").strip()
    order.billing_postcode = (postcode or "").strip()
    order.billing_city = (plaats or "").strip()
    order.save(
        update_fields=[
            "billing_email",
            "billing_company",
            "billing_name",
            "billing_address_1",
            "billing_postcode",
            "billing_city",
            "updated_at",
        ]
    )
