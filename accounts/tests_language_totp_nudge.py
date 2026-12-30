"""Aansporing om tweestapsverificatie te vernieuwen in vier talen (BO01T013)."""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

from core.context_processors import _build_nudge

DAG = 60 * 60 * 24

WARM = {
    "nl": (
        "Nog 2 dagen tot de volgende tweestapsverificatie",
        "Over 2 dagen vraagt het systeem opnieuw om je tweestapsverificatie.",
    ),
    "en": (
        "2 days left until the next two-step verification",
        "In 2 days, the system will ask for your two-step verification again.",
    ),
    "de": (
        "Noch 2 Tage bis zur nächsten zweistufigen Verifizierung",
        "In 2 Tagen fragt das System erneut nach deiner zweistufigen Verifizierung.",
    ),
    "fr": (
        "Encore 2 jours avant la prochaine vérification en deux étapes",
        "Dans 2 jours, le système vous demandera de nouveau votre vérification en deux étapes.",
    ),
}
EEN_UUR = {
    "nl": "Nog 1 uur tot de volgende tweestapsverificatie",
    "en": "1 hour left until the next two-step verification",
    "de": "Noch 1 Stunde bis zur nächsten zweistufigen Verifizierung",
    "fr": "Encore 1 heure avant la prochaine vérification en deux étapes",
}
RUSTIG = {
    "nl": "Tweestapsverificatie verloopt binnenkort",
    "en": "Two-step verification expires soon",
    "de": "Die zweistufige Verifizierung läuft bald ab",
    "fr": "La vérification en deux étapes expire bientôt",
}
SJABLOON = {
    "nl": ("Waarom vragen we dit opnieuw?", ">Nu vernieuwen</a>", 'aria-label="Wegklikken"'),
    "en": ("Why are we asking again?", ">Renew now</a>", 'aria-label="Dismiss"'),
    "de": ("Warum fragen wir erneut?", ">Jetzt erneuern</a>", 'aria-label="Ausblenden"'),
    "fr": (
        "Pourquoi vous le demandons-nous à nouveau ?",
        ">Renouveler maintenant</a>",
        'aria-label="Masquer"',
    ),
}
ALLEEN_NL = (
    "Waarom vragen we dit",
    "Nu vernieuwen",
    'aria-label="Wegklikken"',
    "als vertrouwd gemarkeerd",
)


class TotpNudgeTaalTests(SimpleTestCase):
    def test_teksten_uit_python(self) -> None:
        for taal, (titel, tekst) in WARM.items():
            with self.subTest(taal=taal), translation.override(taal):
                nudge = _build_nudge(2 * DAG + 5)
                self.assertEqual(nudge["title"], titel)
                self.assertEqual(nudge["text"], tekst)
                self.assertEqual(_build_nudge(3600 + 5)["title"], EEN_UUR[taal])
                self.assertEqual(_build_nudge(7 * DAG)["title"], RUSTIG[taal])

    def test_sjabloon(self) -> None:
        for taal, regels in SJABLOON.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = " ".join(
                    render_to_string(
                        "backoffice/includes/_totp_nudge.html",
                        {"totp_nudge": _build_nudge(2 * DAG + 5)},
                    ).split()
                )
                for regel in regels:
                    self.assertIn(regel, html)
                if taal != "nl":
                    for tekst in ALLEEN_NL:
                        self.assertNotIn(tekst, html)
