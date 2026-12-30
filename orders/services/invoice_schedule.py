"""
Invoice schedule helpers for calculating next invoice dates and period boundaries.

Pure functions — no database access, only date calculations.
"""

from __future__ import annotations

from datetime import date, timedelta


def calculate_next_invoice_date(
    frequency: str,
    invoice_day_of_week: int,
    from_date: date | None = None,
) -> date | None:
    """
    Bereken de eerstvolgende factuurdatum op basis van frequentie.

    Args:
        frequency: 'weekly', 'biweekly', 'monthly', of 'manual'
        invoice_day_of_week: 0=maandag t/m 6=zondag
        from_date: startpunt voor berekening (default: vandaag)

    Returns:
        De eerstvolgende factuurdatum, of None bij 'manual'.
    """
    if frequency == "manual":
        return None

    if from_date is None:
        from_date = date.today()

    if frequency in ("weekly", "biweekly"):
        current_dow = from_date.weekday()  # 0=ma t/m 6=zo
        days_ahead = (invoice_day_of_week - current_dow) % 7
        if days_ahead == 0:
            # from_date is zelf die dag -> volgende week
            days_ahead = 7
        next_date = from_date + timedelta(days=days_ahead)
        if frequency == "biweekly":
            next_date += timedelta(weeks=1)
        return next_date

    if frequency == "monthly":
        # 1e van de volgende maand
        if from_date.month == 12:
            return date(from_date.year + 1, 1, 1)
        return date(from_date.year, from_date.month + 1, 1)

    return None


def advance_invoice_date(frequency: str, from_date: date) -> date | None:
    """
    Schuif een factuurdatum één frequentie-interval vooruit vanaf ``from_date``.

    Anders dan ``calculate_next_invoice_date`` ankert dit NIET op de tenant-
    factuurdag, maar telt het puur het interval op vanaf de gegeven datum
    (volg-mijn-datum): het ritme blijft hangen op de door de bakker gekozen
    datum. Bedoeld voor het doortellen van ``next_invoice_date`` na een factuur.

    Args:
        frequency: 'weekly', 'biweekly', 'monthly', of 'manual'
        from_date: de huidige factuurdatum (startpunt).

    Returns:
        De volgende factuurdatum, of None bij 'manual'/onbekende frequentie.
        Maandelijks behoudt de dag-van-de-maand, geclampt op het aantal dagen
        in de doelmaand (31 jan -> 28/29 feb).
    """
    if frequency == "weekly":
        return from_date + timedelta(weeks=1)
    if frequency == "biweekly":
        return from_date + timedelta(weeks=2)
    if frequency == "monthly":
        month = from_date.month + 1
        year = from_date.year
        if month == 13:
            month = 1
            year += 1
        day = min(from_date.day, _days_in_month(year, month))
        return date(year, month, day)
    return None


def get_invoice_period_start(
    frequency: str,
    invoice_date: date,
    last_invoiced_at: date | None = None,
) -> date:
    """
    Bereken de startdatum van de facturatieperiode (voor order-filtering).

    Als last_invoiced_at gevuld is, wordt die datum gebruikt (graceperiode bij
    frequentie-wissel). Anders: invoice_date minus de frequentie-duur.

    Args:
        frequency: 'weekly', 'biweekly', of 'monthly'
        invoice_date: de factuurdatum (einde van de periode)
        last_invoiced_at: datum van de vorige factuur (optioneel)

    Returns:
        Startdatum van de periode.
    """
    if last_invoiced_at is not None:
        return last_invoiced_at

    if frequency == "weekly":
        return invoice_date - timedelta(weeks=1)
    if frequency == "biweekly":
        return invoice_date - timedelta(weeks=2)
    if frequency == "monthly":
        # 1 maand terug
        month = invoice_date.month - 1
        year = invoice_date.year
        if month == 0:
            month = 12
            year -= 1
        # Clamp dag naar max dagen in die maand
        day = min(invoice_date.day, _days_in_month(year, month))
        return date(year, month, day)

    return invoice_date


def _days_in_month(year: int, month: int) -> int:
    """Geeft het aantal dagen in een maand."""
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - timedelta(days=1)).day
