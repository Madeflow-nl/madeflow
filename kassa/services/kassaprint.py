"""De kassa-paden roepen het printen aan via deze ene deur (PLAN_BONPRINTERS C4b, ADR-0024).

Printen mag een verkoop, tafel of webhook nooit breken: een fout wordt gelogd en de verkoop gaat
door. Een soort zonder printer wordt ook gelogd; de kassa toont dat zelf aan de hand van de
instellingen (C7), zodat het niet afhangt van dit ene antwoord.

Aanroepen ná de transactie van de verkoop: dan bestaan de regels en de status al, en een
teruggedraaide verkoop laat geen bon achter.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from core.logging import get_logger
from kassa.models_bonprinter import BonPrinter
from kassa.services import printopdracht

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice
    from orders.models import Order

logger = get_logger(__name__)


def medewerker_naam(actor: AbstractBaseUser | AnonymousUser | None) -> str:
    if actor is None or not getattr(actor, "is_authenticated", False):
        return ""
    voornaam: str = getattr(actor, "first_name", "") or ""
    return voornaam or str(getattr(actor, "username", ""))


def _veilig(functie: str, order: Order, **kwargs: Any) -> printopdracht.PrintUitkomst | None:
    # Een zaak zonder printers (de meeste bakkerijen) kost zo één query en verder niets.
    if not BonPrinter.objects.for_tenant(kwargs["tenant"]).filter(actief=True).exists():
        return None
    try:
        uitkomst: printopdracht.PrintUitkomst = getattr(printopdracht, functie)(
            order=order, **kwargs
        )
    except Exception:  # noqa: BLE001 - printen breekt nooit de verkoop (ADR-0024 Regel 6)
        logger.exception("bonprinter_opdracht_mislukt", functie=functie, order_id=order.pk)
        return None
    if uitkomst.zonder_printer:
        logger.warning(
            "bonprinter_geen_printer", soorten=uitkomst.zonder_printer, order_id=order.pk
        )
    return uitkomst


def na_bestellen(
    *,
    tenant: Tenant,
    order: Order,
    kop: str,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    apparaat: KassaTrustedDevice | None = None,
) -> printopdracht.PrintUitkomst | None:
    """Tafel geopend of bijbesteld: de nieuwe regels naar bar en keuken."""
    return _veilig(
        "productiebonnen",
        order,
        tenant=tenant,
        apparaat=apparaat,
        kop=kop,
        medewerker=medewerker_naam(actor),
    )


def na_afrekenen(
    *,
    tenant: Tenant,
    order: Order,
    contant: bool,
    kop: str = "",
    actor: AbstractBaseUser | AnonymousUser | None = None,
    apparaat: KassaTrustedDevice | None = None,
) -> printopdracht.PrintUitkomst | None:
    """Afgerekend (balie, tafel of webhook): productiebonnen, klantbon en la volgens de zaak."""
    return _veilig(
        "na_afrekenen",
        order,
        tenant=tenant,
        contant=contant,
        apparaat=apparaat,
        kop=kop or (apparaat.label if apparaat else ""),
        medewerker=medewerker_naam(actor),
    )


def cadeaubonnen_na_afhalen(
    *,
    tenant: Tenant,
    order: Order,
    apparaat: KassaTrustedDevice | None = None,
) -> printopdracht.PrintUitkomst | None:
    """Afgehaald aan de kassa: de cadeaubonnen uit de bestelling op de klantbon-printer.

    De klant staat aan de balie en krijgt de bon mee, ook als hij geen e-mailadres gaf. Eén
    keer per bestelling (vaste sleutel). Aangeroepen na contant of pin zonder terminal
    (``pickup_settle``) en na pin via de terminal, QR of bitcoin
    (``finalize_kassa_pickup_after_payment``). Geen query voor een zaak zonder cadeaubonnen.
    """
    if not tenant.gift_vouchers_enabled:
        return None
    return _veilig(
        "cadeaubonnen", order, tenant=tenant, sleutel=f"afgehaald:{order.pk}", apparaat=apparaat
    )
