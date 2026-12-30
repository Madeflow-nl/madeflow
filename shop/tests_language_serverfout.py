"""Foutpagina "er ging iets mis" (500) in de actieve taal (26T012).

`500.html` is een losse pagina zonder webshopbasis; `<html lang>` en de teksten volgen de
actieve taal, ook zonder request-context. NL woordelijk gelijk.
"""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

TEKSTEN = {
    "nl": (
        '<html lang="nl">',
        "<title>Er ging iets mis</title>",
        "Er is een onverwachte fout opgetreden. Probeer het opnieuw of neem contact met ons op",
        ">Terug naar home</a>",
        ">Opnieuw proberen</button>",
        "Excuses voor het ongemak.</p>",
    ),
    "en": (
        '<html lang="en">',
        "<title>Something went wrong</title>",
        "An unexpected error occurred. Please try again or contact us if the problem persists.",
        ">Back to home</a>",
        ">Try again</button>",
        "Sorry for the inconvenience.</p>",
    ),
    "de": ('<html lang="de">', "Etwas ist schiefgelaufen", "Entschuldige die Unannehmlichkeiten."),
    "fr": ('<html lang="fr">', "Un problème est survenu", "Veuillez nous excuser pour la gêne"),
}


class ServerfoutTalenTests(SimpleTestCase):
    def test_serverfout_in_de_actieve_taal(self) -> None:
        for taal, teksten in TEKSTEN.items():
            with translation.override(taal):
                html = " ".join(render_to_string("500.html").split())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
