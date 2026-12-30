"""Thuis-telling: heeft elke bestelling precies één plek in de boekhouding?

Een bestelling hoort in een dagomzet, op een factuur, of heeft een benoemde reden
waarom er geen omzet is. Deze module telt wat daarbuiten valt. Alleen lezen: er
wordt niets geboekt, gewijzigd of gemeld. Zie docs/plans/PLAN_BOEKING_GATEN.md.

De bestaande controles leggen "wat verstuurd is" naast "wat in het pakket staat".
Deze telling legt "wat verstuurd had moeten worden" ernaast.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from django.db.models import DecimalField, Exists, OuterRef, Q, QuerySet, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.constants import ORDER_STATUS_COMPLETED

if TYPE_CHECKING:
    from core.models import Tenant

UNSETTLED_METHODS = ("not_paid", "")
NOT_BOOKED = ("skipped", "pending", "failed", "failed_permanent")


@dataclass(frozen=True)
class Finding:
    """Eén telling: sleutel, uitleg in gewone taal, en de rijen zelf."""

    key: str
    label: str
    rows: QuerySet[Any]
    amount_field: str

    def count(self) -> int:
        return self.rows.count()

    def total(self) -> Any:
        return self.rows.aggregate(
            s=Coalesce(Sum(self.amount_field), 0, output_field=DecimalField())
        )["s"]


def _homeless_completed(
    tenant: Tenant, since: date | None, until: date | None = None
) -> QuerySet[Any]:
    """Afgeronde bestellingen zonder dagomzet en zonder factuur, bedrag boven nul."""
    from orders.models import Order

    qs = (
        Order.objects.filter(
            Q(invoice__isnull=True) | Q(invoice__via_dagomzet=True),
            tenant=tenant,
            status=ORDER_STATUS_COMPLETED,
            daily_revenue__isnull=True,
            total__gt=0,
        )
        .exclude(is_split_parent=True)
        .exclude(paid_via_split_parent=True)
        .exclude(import_reference__gt="")
        # Een vastgelegde reden "geen omzet" is ook een thuis.
        .exclude(no_revenue__isnull=False)
    )
    if since is not None:
        qs = qs.filter(completed_at__date__gte=since)
    if until is not None:
        qs = qs.filter(completed_at__date__lte=until)
    return qs


def _paid_order_payment() -> Exists:
    from payments.models import Payment

    return Exists(
        Payment.objects.filter(
            order_id=OuterRef("pk"), status="paid", purpose=Payment.PURPOSE_ORDER
        )
    )


def paid_without_home(
    tenant: Tenant, since: date | None = None, until: date | None = None
) -> QuerySet[Any]:
    """Geld is binnen (betaalde betaling op de bestelling), maar er is geen boeking.

    Op rekening blijft buiten: die loopt via de factuurronde. Een bestelling waarvan
    de betaalwijze wel een omzet-betaalwijze is, wacht hooguit op de nachtrun en is
    het terrein van de bestaande wees-controle.
    """
    return (
        _homeless_completed(tenant, since, until)
        .filter(payment_method__in=UNSETTLED_METHODS, refunded_at__isnull=True)
        .filter(_paid_order_payment())
    )


def completed_without_settlement(
    tenant: Tenant, since: date | None = None, until: date | None = None
) -> QuerySet[Any]:
    """Afgerond als "niet betaald", zonder betaling, zonder factuur en zonder reden."""
    return (
        _homeless_completed(tenant, since, until)
        .filter(payment_method__in=UNSETTLED_METHODS)
        .exclude(_paid_order_payment())
    )


def invoices_not_booked(
    tenant: Tenant, since: date | None = None, until: date | None = None
) -> QuerySet[Any]:
    """Factuur is betaald of verstuurd, maar staat niet in de boekhouding."""
    from orders.models import Invoice

    qs = Invoice.objects.filter(tenant=tenant, accounting_sync_status__in=NOT_BOOKED).filter(
        Q(is_paid=True) | Q(sent_at__isnull=False)
    )
    if since is not None:
        qs = qs.filter(invoice_date__gte=since)
    if until is not None:
        qs = qs.filter(invoice_date__lte=until)
    return qs


def split_children_with_invoice(
    tenant: Tenant, since: date | None = None, until: date | None = None
) -> QuerySet[Any]:
    """Deel van een betaalde gesplitste bestelling met een eigen factuur: omzet dubbel."""
    from orders.models import Order

    qs = Order.objects.filter(tenant=tenant, paid_via_split_parent=True, invoice__isnull=False)
    if since is not None:
        qs = qs.filter(order_date__date__gte=since)
    if until is not None:
        qs = qs.filter(order_date__date__lte=until)
    return qs


def minus_without_plus(
    tenant: Tenant, since: date | None = None, until: date | None = None
) -> QuerySet[Any]:
    """Min-correctie op de dagomzet voor een bestelling die daarna nergens geboekt is.

    Een geannuleerde of terugbetaalde bestelling hoort een min te hebben; die telt
    niet. Wat overblijft is een afgeronde bestelling die uit de dagomzet is gehaald
    (voor een factuur) terwijl die factuur ontbreekt of niet geboekt is.
    """
    from orders.models import DailyRevenue

    qs = DailyRevenue.objects.filter(
        tenant=tenant,
        is_correction=True,
        total_incl_vat__lt=0,
        correction_order__status=ORDER_STATUS_COMPLETED,
        correction_order__daily_revenue__isnull=True,
    ).filter(
        Q(correction_order__invoice__isnull=True)
        | Q(correction_order__invoice__accounting_sync_status__in=NOT_BOOKED)
    )
    if since is not None:
        qs = qs.filter(date__gte=since)
    if until is not None:
        qs = qs.filter(date__lte=until)
    return qs


def has_active_accounting(tenant: Tenant) -> bool:
    from orders.models import AccountingConfig

    return AccountingConfig.objects.filter(tenant=tenant, is_active=True).exists()


# Hoe lang een factuur op zijn boeking mag wachten, per ingestelde frequentie. Bij
# "off" boekt de bakkerij met de hand en is wachten geen fout.
INVOICE_GRACE_DAYS = {"per_invoice": 1, "daily": 1, "weekly": 8, "monthly": 32}


def invoice_grace_days(tenant: Tenant) -> int | None:
    """Dagen wachttijd voor facturen; ``None`` als er niets automatisch geboekt wordt."""
    from orders.models import AccountingConfig

    config = AccountingConfig.objects.filter(tenant=tenant, is_active=True).first()
    if config is None:
        return None
    return INVOICE_GRACE_DAYS.get(config.sync_frequency)


def findings(
    tenant: Tenant,
    since: date | None = None,
    until: date | None = None,
    invoices_until: date | None = None,
) -> list[Finding]:
    """Alle tellingen voor één bakkerij, in vaste volgorde."""
    invoices_until = invoices_until or until
    result = [
        Finding(
            "paid_without_home",
            "Betaald, maar in geen dagomzet en op geen factuur",
            paid_without_home(tenant, since, until),
            "total",
        ),
        Finding(
            "completed_without_settlement",
            "Afgerond zonder betaling, factuur of reden",
            completed_without_settlement(tenant, since, until),
            "total",
        ),
        Finding(
            "split_child_with_invoice",
            "Deel van een betaalde gesplitste bestelling met een eigen factuur",
            split_children_with_invoice(tenant, since, until),
            "total",
        ),
    ]
    if has_active_accounting(tenant):
        result += [
            Finding(
                "invoice_not_booked",
                "Factuur betaald of verstuurd, niet in de boekhouding",
                invoices_not_booked(tenant, since, invoices_until),
                "total_incl_vat",
            ),
            Finding(
                "minus_without_plus",
                "Uit de dagomzet gehaald voor een factuur die niet geboekt is",
                minus_without_plus(tenant, since, invoices_until),
                "total_incl_vat",
            ),
        ]
    return result


# De dagomzet-nachtrun (``generate_daily_revenue``) staat in de crontab op 22:30. Cron plant
# in UTC: de ``TZ=Europe/Amsterdam`` bovenin de crontab geldt alleen voor de taak zelf.
# tests/test_installaties.py bewaakt dat de crontabs deze tijd houden.
DAGOMZET_RUN_UTC = time(22, 30)


def dagomzet_vandaag(now: datetime | None = None) -> date:
    """De lokale datum van de laatste dagomzet-nachtrun: de "vandaag" voor ``due_findings``.

    De dagomzet boekt tot en met de dag vóór zijn eigen lokale datum. In de wintertijd
    loopt hij om 23:30, en de thuis-controle van 23:20 UTC pas om 00:20: met
    ``timezone.localdate()`` verwachtte die al een dagomzet voor de dag die net voorbij
    was, en meldde hij een kassabetaling van die dag als "zonder boeking" (KRS-2026-3361,
    26 dec 2026). In de zomertijd lopen beide na middernacht en klopte het wel. Met deze
    datum nemen controle en dagomzet hetzelfde "gisteren", in beide seizoenen.
    """
    utc_now = (now or timezone.now()).astimezone(UTC)
    run = datetime.combine(utc_now.date(), DAGOMZET_RUN_UTC, tzinfo=UTC)
    if utc_now < run:
        run -= timedelta(days=1)
    return timezone.localtime(run).date()


def due_findings(tenant: Tenant, today: date) -> list[Finding]:
    """Wat vandaag al een thuis had moeten hebben.

    De dagomzet van 22:30 dekt tot en met gisteren, dus een bestelling van vandaag
    is nog niet te laat. Een factuur krijgt de wachttijd van de ingestelde
    frequentie; boekt de bakkerij met de hand, dan vallen de factuurtellingen weg.
    """
    grace = invoice_grace_days(tenant)
    result = findings(
        tenant,
        until=today - timedelta(days=1),
        invoices_until=today - timedelta(days=grace) if grace is not None else None,
    )
    if grace is None:
        result = [f for f in result if f.key not in ("invoice_not_booked", "minus_without_plus")]
    return result
