"""Meldingen van de extra open dagen van een locatie in vier talen (BO08T014)."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.utils import translation

from orders.services.extra_open_days import LocationDays, parse_extra_open_days

VANDAAG = date(2026, 11, 18)
WINKEL = LocationDays(open_days=[4, 5, 6, 7], available_until=date(2026, 12, 31))

MELDINGEN = {
    "nl": [
        "Vul bij elke extra dag een datum, een begintijd en een eindtijd in.",
        "Ongeldige datum bij de extra dagen.",
        "Ongeldige tijd bij 02-12-2026. Gebruik uren en minuten.",
        "Bij 02-12-2026 moet de begintijd vóór de eindtijd liggen.",
        "17-11-2026 ligt in het verleden. Kies een datum in de toekomst.",
        "Op donderdag is deze locatie al open.",
        "06-01-2027 valt buiten de periode van deze locatie.",
        "Deze locatie is elke dag open; een extra dag is niet nodig.",
        "02-12-2026 staat er twee keer bij de extra dagen.",
    ],
    "en": [
        "Enter a date, a start time and an end time for each extra day.",
        "Invalid date in the extra days.",
        "Invalid time for 02-12-2026. Use hours and minutes.",
        "For 02-12-2026 the start time must be before the end time.",
        "17-11-2026 is in the past. Choose a date in the future.",
        "This location is already open on Thursday.",
        "06-01-2027 falls outside the period of this location.",
        "This location is open every day; an extra day is not needed.",
        "02-12-2026 appears twice in the extra days.",
    ],
    "de": [
        "Gib für jeden zusätzlichen Tag ein Datum, eine Beginnzeit und eine Endzeit an.",
        "Ungültiges Datum bei den zusätzlichen Tagen.",
        "Ungültige Uhrzeit bei 02-12-2026. Verwende Stunden und Minuten.",
        "Bei 02-12-2026 muss die Beginnzeit vor der Endzeit liegen.",
        "17-11-2026 liegt in der Vergangenheit. Wähle ein Datum in der Zukunft.",
        "Dieser Standort ist am Donnerstag bereits geöffnet.",
        "06-01-2027 liegt außerhalb des Zeitraums dieses Standorts.",
        "Dieser Standort ist jeden Tag geöffnet; ein zusätzlicher Tag ist nicht nötig.",
        "02-12-2026 kommt bei den zusätzlichen Tagen zweimal vor.",
    ],
    "fr": [
        "Indiquez une date, une heure de début et une heure de fin pour chaque jour d’ouverture.",
        "Date non valide dans les jours d’ouverture.",
        "Heure non valide pour le 02-12-2026. Utilisez les heures et les minutes.",
        "Pour le 02-12-2026, l’heure de début doit précéder l’heure de fin.",
        "Le 17-11-2026 est dans le passé. Choisissez une date future.",
        "Ce point de vente est déjà ouvert le jeudi.",
        "Le 06-01-2027 est en dehors de la période de ce point de vente.",
        "Ce point de vente est ouvert tous les jours ; un jour supplémentaire n’est pas nécessaire.",
        "Le 02-12-2026 apparaît deux fois dans les jours d’ouverture.",
    ],
}
GEVALLEN = [
    (["2026-12-02"], [""], ["12:00"], WINKEL),
    (["2026-13-45"], ["08:00"], ["12:00"], WINKEL),
    (["2026-12-02"], ["8 uur"], ["12:00"], WINKEL),
    (["2026-12-02"], ["12:00"], ["08:00"], WINKEL),
    (["2026-11-17"], ["08:00"], ["12:00"], WINKEL),
    (["2026-11-19"], ["08:00"], ["12:00"], WINKEL),
    (["2027-01-06"], ["08:00"], ["12:00"], WINKEL),
    (["2026-12-02"], ["08:00"], ["12:00"], LocationDays(open_days=[])),
    (["2026-12-02", "2026-12-02"], ["08:00", "08:00"], ["12:00", "12:00"], WINKEL),
]


class ExtraOpenDagenMeldingenTests(SimpleTestCase):
    def test_meldingen_per_taal(self) -> None:
        for taal, verwacht in MELDINGEN.items():
            for (dates, starts, ends, location), tekst in zip(GEVALLEN, verwacht, strict=True):
                with translation.override(taal), self.assertRaises(ValidationError) as ctx:
                    parse_extra_open_days(dates, starts, ends, today=VANDAAG, location=location)
                self.assertEqual(ctx.exception.messages, [tekst], taal)
