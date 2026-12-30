"""Pure date-helpers voor schedule-berekening en tenant-vakantie-check.

Geen DB, geen ORM-import. Alleen `datetime` plus FREQUENCY_* constants uit
recurring_orders.models. Functies zijn idempotent: zelfde input geeft zelfde
output, onafhankelijk van tijd of omgeving.

`calculate_next_run_date` berekent voor een gegeven `from_date` (meestal de
`schedule.next_run_date` van de cron-run die NET klaar is) de volgende run-datum
voor die schedule.

NL-feestdagen zijn NIET leidend voor skip-beslissingen: de bakker bepaalt via
openingsdagen en blokkerende mededelingen (sluitingen) wanneer er geen orders
gegenereerd worden. De sluiting-skip zelf zit in de cron-command (per schedule
via ``announcements.services.blocked_dates_for``), niet hier.
"""

from __future__ import annotations

from datetime import date, timedelta

from recurring_orders.models import (
    FREQUENCY_BIWEEKLY,
    FREQUENCY_CUSTOM_INTERVAL,
    FREQUENCY_MONTHLY,
    FREQUENCY_SPECIFIC_WEEKDAYS,
    FREQUENCY_WEEKLY,
)


def calculate_next_run_date(
    *,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
    from_date: date,
) -> date:
    """Bereken volgende run-datum voor een schedule.

    Args:
        frequency: een van de FREQUENCY_* constants.
        weekday_mask: lijst met weekdagen 0-6 (ma=0, zo=6). Alleen relevant
            bij specific_weekdays.
        interval_days: aantal dagen tussen runs (1-365). Alleen relevant bij
            custom_interval.
        from_date: huidige run-datum (de berekening produceert de NA-volgende).

    Returns:
        Volgende run-datum.

    Raises:
        ValueError: bij ongeldige combinatie van frequency en parameters.
    """
    if frequency == FREQUENCY_WEEKLY:
        return from_date + timedelta(days=7)

    if frequency == FREQUENCY_BIWEEKLY:
        return from_date + timedelta(days=14)

    if frequency == FREQUENCY_MONTHLY:
        return _next_monthly(from_date)

    if frequency == FREQUENCY_SPECIFIC_WEEKDAYS:
        return _next_specific_weekdays(from_date, weekday_mask)

    if frequency == FREQUENCY_CUSTOM_INTERVAL:
        if interval_days is None or interval_days < 1 or interval_days > 365:
            raise ValueError(
                "custom_interval vereist interval_days in range 1-365 " f"(kreeg {interval_days})."
            )
        return from_date + timedelta(days=interval_days)

    raise ValueError(f"Onbekende frequency: {frequency!r}")


def first_run_after(
    *,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
    from_date: date,
    until_date: date,
) -> date:
    """Eerste geplande afhaal STRIKT na until_date ("tot en met"-grens).

    Bouwsteen voor het doorschuiven bij pauzeren: gegeven de huidige
    `from_date` (meestal `schedule.next_run_date`) en een pauze "tot en met
    `until_date`", lever de eerste afhaaldag op die strikt na `until_date`
    valt. De grens is inclusief: `until_date` zelf valt in de pauze en telt
    dus niet als eerste afhaal erna.

    Contract:
        - Retourneert altijd een datum > until_date.
        - Als `from_date` zelf al > until_date is, wordt `from_date`
          ongewijzigd teruggegeven (geen pauze nodig).
        - Pure functie: geen DB, geen klok. Zelfde input geeft zelfde output.

    Args:
        frequency: een van de FREQUENCY_* constants.
        weekday_mask: weekdagen 0-6 (ma=0, zo=6). Alleen bij specific_weekdays.
        interval_days: dagen tussen runs (1-365). Alleen bij custom_interval.
        from_date: huidige afhaaldatum om vanaf door te schuiven.
        until_date: laatste dag van de pauze (inclusief).

    Returns:
        Eerste afhaaldatum strikt na until_date.

    Raises:
        ValueError: bij een ongeldige frequency-config (via
            `calculate_next_run_date`), of als de iteratie-cap (366) wordt
            geraakt. De cap kan bij een geldige config alleen ontstaan bij een
            absurd lange pauze op dag-interval; elke normale config advanceert
            minstens 1 dag per stap en termineert ruim binnen de cap.
    """
    run = from_date
    for _ in range(366):
        if run > until_date:
            return run
        run = calculate_next_run_date(
            frequency=frequency,
            weekday_mask=weekday_mask,
            interval_days=interval_days,
            from_date=run,
        )
    raise ValueError(
        "first_run_after raakte de iteratie-cap (366) zonder een afhaal na "
        f"{until_date} te vinden vanaf {from_date} (frequency={frequency!r}). "
        "Vermoedelijk een kapotte config of een onrealistisch lange pauze."
    )


def _next_monthly(from_date: date) -> date:
    """Voeg een maand toe, clamp dag naar laatste dag van doelmaand indien nodig.

    Bijvoorbeeld 31 januari -> 28 of 29 februari afhankelijk van schrikkeljaar.
    """
    target_month = from_date.month + 1
    target_year = from_date.year
    if target_month > 12:
        target_month = 1
        target_year += 1
    last_day = _last_day_of_month(target_year, target_month)
    target_day = min(from_date.day, last_day)
    return date(target_year, target_month, target_day)


def _next_specific_weekdays(from_date: date, weekday_mask: list[int]) -> date:
    """Eerstvolgende dag NA from_date waarvan weekday in mask zit."""
    if not weekday_mask:
        raise ValueError("specific_weekdays vereist een non-lege weekday_mask.")
    if any(d < 0 or d > 6 for d in weekday_mask):
        raise ValueError(f"weekday_mask waarden moeten in range 0-6 liggen (kreeg {weekday_mask}).")
    mask = set(weekday_mask)
    # Check de 7 dagen na from_date; minstens een daarvan matcht een mask-dag.
    for offset in range(1, 8):
        candidate = from_date + timedelta(days=offset)
        if candidate.weekday() in mask:
            return candidate
    # Onbereikbaar gezien de mask non-leeg is en mask-waarden 0-6.
    raise AssertionError("specific_weekdays kon geen volgende dag vinden binnen 7 dagen.")


def _last_day_of_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - timedelta(days=1)).day
