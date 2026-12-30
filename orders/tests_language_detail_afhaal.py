"""Afhaalkaart van de bestelling in vier talen (BO04T036, BO04T037)."""

from __future__ import annotations

from datetime import time
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from orders.tests_language_hulp import BestellingTaalTestCase

KAART = {
    "nl": ("Afhaalgegevens wijzigen", "— Geen locatie —", "maandag", "is gesloten op"),
    "en": ("Edit collection details", "— No location —", "Monday", "is closed on"),
    "de": ("Abholdaten ändern", "— Kein Standort —", "Montag", "ist am"),
    "fr": ("Modifier les informations de retrait", "— Aucun lieu —", "lundi", "est fermé le"),
}
BLOKKEN = {
    "nl": ("- Geen vaste tijd -", "(3/3 - vol)", "(1/3 bezet)"),
    "en": ("- No fixed time -", "(3/3 - full)", "(1/3 booked)"),
    "de": ("- Keine feste Zeit -", "(3/3 - voll)", "(1/3 belegt)"),
    "fr": ("- Pas d’heure fixe -", "(3/3 - complet)", "(1/3 réservés)"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class AfhaalkaartTaalTests(BestellingTaalTestCase):
    def test_kaart_en_script_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2101")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in KAART.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Afhaalgegevens wijzigen", html)

    def test_tijdsblokken_per_taal(self) -> None:
        opties = [
            SimpleNamespace(
                value="09:00",
                is_full=True,
                is_selected=False,
                capacity=3,
                usage=3,
                start=time(9, 0),
                end=time(10, 0),
            ),
            SimpleNamespace(
                value="10:00",
                is_full=False,
                is_selected=False,
                capacity=3,
                usage=1,
                start=time(10, 0),
                end=time(11, 0),
            ),
        ]
        for taal, regels in BLOKKEN.items():
            with translation.override(taal):
                html = " ".join(
                    render_to_string(
                        "orders/detail/_pickup_slot_options.html", {"slot_options": opties}
                    ).split()
                )
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


MODALS = {
    "nl": (
        "Klant informeren?",
        "Tijdsblok is vol",
        "Niet genoeg productie-capaciteit",
        "Toch doorzetten",
    ),
    "en": (
        "Inform the customer?",
        "Time slot is full",
        "Not enough production capacity",
        "Continue anyway",
    ),
    "de": (
        "Kunde informieren?",
        "Zeitfenster ist voll",
        "Nicht genug Produktionskapazität",
        "Trotzdem fortfahren",
    ),
    "fr": (
        "Informer le client ?",
        "Le créneau est complet",
        "Capacité de production insuffisante",
        "Continuer quand même",
    ),
}
ZINNEN = {
    "nl": "De afhaaldatum wordt <strong",
    "en": "The collection date will be <strong",
    "de": "Das Abholdatum wird <strong",
    "fr": "La date de retrait sera le <strong",
}


@override_settings(ALLOWED_HOSTS=["*"])
class AfhaalModalsTaalTests(BestellingTaalTestCase):
    def test_modals_per_taal(self) -> None:
        self.tenant.time_slots_enabled = True
        self.tenant.save()
        order = self.maak_bestelling(order_number="2102")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in MODALS.items():
            html = self.pagina(taal, url)
            for regel in regels + (ZINNEN[taal],):
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Klant informeren?", html)
