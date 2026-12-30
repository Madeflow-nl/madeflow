"""Wat hoort bij deze boekhoudkoppeling: de regel voor wisselen van pakket.

Eén regel: vóór de startdatum hoort alles bij het oude pakket, vanaf de startdatum bij het
nieuwe, en niets staat in allebei. Zie docs/features/boekhoudpakket-wisselen.md.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.db.models import Q, QuerySet

from core.exceptions import AccountingSyncError
from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

    from orders.models import AccountingConfig

# Geen fout en geen wachtrij: deze boeking hoort niet in de huidige koppeling.
OUT_OF_SCOPE = "out_of_scope"
# Ontkoppeld terwijl hij nog niet geboekt was (COMMIT_6d): de bakker boekt hem zelf. Geen enkel
# pakket krijgt hem nog, ook een later pakket niet, en de startdatum haalt hem niet terug.
SELF_BOOKED = "self_booked"


def in_scope(config: AccountingConfig, booking_date: date) -> bool:
    """Valt deze boekdatum binnen de koppeling? Zonder startdatum: altijd."""
    return config.books_from is None or booking_date >= config.books_from


def in_other_package(record: Any, config: AccountingConfig) -> bool:
    """Staat dit record in een ander pakket dan de huidige koppeling?

    Een leeg pakket is een record van vóór dit veld bestond; de datamigratie heeft die gevuld
    met het pakket van toen, dus leeg komt alleen nog voor bij records zonder koppeling.
    """
    return bool(record.accounting_provider) and record.accounting_provider != config.provider


def only_this_package(queryset: QuerySet[Any], config: AccountingConfig) -> QuerySet[Any]:
    """Laat boekingen uit een ander pakket weg (controle en teruglezen)."""
    return queryset.exclude(~Q(accounting_provider="") & ~Q(accounting_provider=config.provider))


def mark_out_of_scope(record: Any) -> None:
    """Zet een factuur of dagomzet op 'buiten koppeling': wordt niet geboekt en niet herkanst."""
    # audit: geen gebruikersactie - gevolg van de startdatum, vastgelegd bij het instellen ervan
    record.accounting_sync_status = OUT_OF_SCOPE
    record.save(update_fields=["accounting_sync_status", "updated_at"])


def _other_package_from(config: AccountingConfig, start: date) -> bool:
    """Staan er vanaf deze datum boekingen in een ander pakket dan dat van deze koppeling?"""
    from orders.models import DailyRevenue, Invoice

    other = ~Q(accounting_provider="") & ~Q(accounting_provider=config.provider)
    return (
        Invoice.objects.filter(other, tenant=config.tenant, invoice_date__gte=start).exists()
        or DailyRevenue.objects.filter(other, tenant=config.tenant, date__gte=start).exists()
    )


def _back_in_scope(config: AccountingConfig, start: date | None) -> None:
    """Na het vervroegen van de startdatum: wat nu binnen de koppeling valt weer aanbieden."""
    from orders.models import DailyRevenue, Invoice

    invoices = Invoice.objects.filter(tenant=config.tenant, accounting_sync_status=OUT_OF_SCOPE)
    days = DailyRevenue.objects.filter(tenant=config.tenant, accounting_sync_status=OUT_OF_SCOPE)
    if start is not None:
        invoices = invoices.filter(invoice_date__gte=start)
        days = days.filter(date__gte=start)
    invoices.update(accounting_sync_status="pending")
    days.update(accounting_sync_status="pending")


def list_follows_start(config: AccountingConfig) -> bool:
    """Is voor dit pakket de ingangsdatum van de boekingenlijst gelijk aan de startdatum?"""
    from orders.services.providers.registry import provider_for, uses_contract

    return uses_contract(config.provider) and provider_for(config).capabilities.list_from_start


def _list_started(config: AccountingConfig) -> bool:
    from orders.models import AccountingEntry

    return AccountingEntry.objects.dagomzet().filter(tenant=config.tenant).exists()


def _switch_allows(config: AccountingConfig, value: date | None) -> bool:
    """Pakketwissel (COMMIT_6c): mag de startdatum na de ingangsdatum van de lijst komen?

    Alleen als de periode van de lijst al deels in een ander pakket staat; dan schuift de lijst
    mee naar de nieuwe startdatum. Wat ervoor ligt hoort bij het oude pakket of bij "zelf boeken".
    """
    return (
        value is not None
        and config.list_from is not None
        and value > config.list_from
        and _other_package_from(config, config.list_from)
    )


def check_books_from(config: AccountingConfig, value: date | None) -> None:
    """Mag dit de startdatum zijn? De 1e van een maand, en niet over een ander pakket heen.

    Volgt de ingangsdatum van de boekingenlijst de startdatum, dan ligt die vast zodra er een
    regel bestaat: dezelfde waarde opnieuw opslaan mag, een andere niet.
    """
    if (
        list_follows_start(config)
        and value != config.list_from
        and _list_started(config)
        and not _switch_allows(config, value)
    ):
        raise AccountingSyncError(
            "De startdatum ligt vast: er staat al een boeking in de boekingenlijst."
        )
    if value is None:
        return
    if value.day != 1:
        raise AccountingSyncError("Kies de 1e van een maand als startdatum.")
    if _other_package_from(config, value):
        raise AccountingSyncError(
            "Vanaf deze datum staan er al boekingen in een ander boekhoudpakket. "
            "Kies een latere startdatum, zodat niets in twee pakketten komt."
        )


def set_books_from(
    config: AccountingConfig,
    value: date | None,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
) -> None:
    """Leg de startdatum van de koppeling vast. Alleen de 1e van een maand."""
    check_books_from(config, value)
    previous = config.books_from
    config.books_from = value
    fields = ["books_from", "updated_at"]
    if list_follows_start(config) and value is not None and config.list_from != value:
        # Eén datum voor koppeling en lijst: geen rij die binnen de koppeling valt zonder regel.
        config.list_from = value
        fields.append("list_from")
    config.save(update_fields=fields)
    _back_in_scope(config, value)
    log_activity(
        tenant=config.tenant,
        actor=actor,
        action="accounting_books_from_set",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label=config.get_provider_display(),
        changes={
            "books_from": [
                previous.isoformat() if previous else None,
                value.isoformat() if value else None,
            ]
        },
    )


def restore_books_from(config: AccountingConfig) -> None:
    """Bij opnieuw koppelen: de startdatum weer gelijk aan de ingangsdatum van de lijst.

    Ontkoppelen wist de startdatum en nooit de ingangsdatum. De aanroeper slaat ``config`` op.
    """
    # audit: geen gebruikersactie - gevolg van opnieuw koppelen, dat de aanroeper vastlegt
    # Niet bij een ander pakket dan dat van de lijst (COMMIT_6c): dan kiest de bakker een
    # startdatum na het oude pakket, anders staan dagen in twee pakketten.
    if (
        config.list_from is not None
        and list_follows_start(config)
        and not _other_package_from(config, config.list_from)
    ):
        config.books_from = config.list_from


def force_start_date(config: AccountingConfig, value: date) -> None:
    """Alleen voor beheer: verzet de startdatum en de ingangsdatum, ook als er al regels zijn.

    De gewone weg weigert dit. Wat al in de lijst staat blijft staan; regels van vóór de nieuwe
    datum horen daarna bij geen enkele koppeling en moeten met de hand verklaard worden.
    """
    if value.day != 1:
        raise AccountingSyncError("Kies de 1e van een maand als startdatum.")
    if _other_package_from(config, value):
        raise AccountingSyncError(
            "Vanaf deze datum staan er al boekingen in een ander boekhoudpakket."
        )
    previous = (config.books_from, config.list_from)
    config.books_from = value
    config.list_from = value
    config.save(update_fields=["books_from", "list_from", "updated_at"])
    _back_in_scope(config, value)
    log_activity(
        tenant=config.tenant,
        actor=None,
        action="accounting_start_date_forced",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label=config.get_provider_display(),
        changes={
            "books_from": [previous[0].isoformat() if previous[0] else None, value.isoformat()],
            "list_from": [previous[1].isoformat() if previous[1] else None, value.isoformat()],
        },
    )
