"""Terugbetalingskaart van de bestelling in vier talen (BO04T053, BO04T054).

Bedragen lopen via het filter `bedrag` (NL-13a): nl "€ 1.128,55", en "€1,128.55".
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import timezone, translation

VOLTOOID = {
    "nl": ("Terugbetaling", "Teruggestort", "€ 12,50 op"),
    "en": ("Refund", "Refunded", "€12.50 on"),
    "de": ("Rückerstattung", "Zurückerstattet", "12,50 € am"),
    "fr": ("Remboursement", "Remboursé", "12,50 € le"),
}
MISLUKT = {
    "nl": ("Terugbetaling mislukt", "Reden:", "Laatste poging: nu.", "Probeer opnieuw (€ 5,00)"),
    "en": ("Refund failed", "Reason:", "Last attempt: nu.", "Try again (€5.00)"),
    "de": (
        "Rückerstattung fehlgeschlagen",
        "Grund:",
        "Letzter Versuch: nu.",
        "Erneut versuchen (5,00 €)",
    ),
    "fr": ("Échec du remboursement", "Motif :", "Dernière tentative : nu.", "Réessayer (5,00 €)"),
}
CONFIRM = {
    "nl": "Er wordt € 5,00 teruggestort naar de klant. Doorgaan?",
    "en": "€5.00 will be refunded to the customer. Continue?",
    "de": "5,00 € werden an den Kunden zurückerstattet. Fortfahren?",
    "fr": "5,00 € seront remboursés au client. Continuer ?",
}
BEHANDELING = {
    "nl": ("In behandeling", "gestart", "Status verversen"),
    "en": ("Processing", "started", "Refresh status"),
    "de": ("In Bearbeitung", "gestartet", "Status aktualisieren"),
    "fr": ("En cours de traitement", "commencé le", "Actualiser le statut"),
}
GEEN = {
    "nl": ("Geen terugbetaling uitgevoerd.", "Alsnog terugbetalen (€ 5,00)"),
    "en": ("No refund has been made.", "Refund anyway (€5.00)"),
    "de": ("Es wurde keine Rückerstattung durchgeführt.", "Trotzdem zurückerstatten (5,00 €)"),
    "fr": ("Aucun remboursement n’a été effectué.", "Rembourser quand même (5,00 €)"),
}


def _kaart(taal: str, **staat: Any) -> str:
    basis: dict[str, Any] = {
        "show_refund_block": True,
        "refunded_at": None,
        "last_error": None,
        "latest_refund": None,
        "may_start_refund": True,
        "retryable_amount": Decimal("5.00"),
        "pending_amount": Decimal("5.00"),
        "completed": Decimal("12.50"),
    }
    basis.update(staat)
    context = {
        "staff_level": 40,
        "order": SimpleNamespace(id=1),
        "refund_state": SimpleNamespace(**basis),
    }
    with translation.override(taal):
        return " ".join(render_to_string("orders/detail/_refund_status.html", context).split())


class TerugbetalingTaalTests(SimpleTestCase):
    def test_terugbetaald(self) -> None:
        for taal, regels in VOLTOOID.items():
            html = _kaart(taal, refunded_at=timezone.now())
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_mislukt_met_bevestiging(self) -> None:
        for taal, regels in MISLUKT.items():
            html = _kaart(
                taal, last_error=SimpleNamespace(message="x", at="nu"), latest_refund=None
            )
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            self.assertIn(CONFIRM[taal], html)
            if taal != "nl":
                self.assertNotIn("Terugbetaling mislukt", html)

    def test_in_behandeling(self) -> None:
        latest = SimpleNamespace(
            status="processing", created_at=timezone.now(), updated_at=timezone.now()
        )
        for taal, regels in BEHANDELING.items():
            html = _kaart(taal, latest_refund=latest)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_nog_niet_gestart(self) -> None:
        for taal, regels in GEEN.items():
            html = _kaart(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


def _deel(naam: str, taal: str, **context: Any) -> str:
    with translation.override(taal):
        return " ".join(render_to_string(f"orders/detail/{naam}.html", context).split())


class BedragBovenDuizendTests(SimpleTestCase):
    """Per template van de bestelling een bedrag boven 999, in nl en en (NL-13a)."""

    GROOT = Decimal("1128.55")

    def test_terugbetalingskaart(self) -> None:
        verwacht = {"nl": "€ 1.128,55 op", "en": "€1,128.55 on"}
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal):
                html = _kaart(taal, refunded_at=timezone.now(), completed=self.GROOT)
                self.assertIn(tekst, html)

    def test_betaalkaart(self) -> None:
        order = SimpleNamespace(
            id=1,
            status="new",
            invoice=None,
            total_excl_vat=Decimal("1035.37"),
            vat_amount=Decimal("93.18"),
            total_incl_vat=self.GROOT,
            payment_difference=Decimal("1000"),
        )
        staat = SimpleNamespace(show_refund_block=False, paid_amount=Decimal("2128.55"))
        verschil = SimpleNamespace(teruggestort=Decimal("1500"), terug_te_storten=Decimal("0"))
        verwacht = {
            "nl": ("€ 1.035,37", "€ 93,18", "€ 1.128,55", "€ 2.128,55", "€ 1.000,00", "€ 1.500,00"),
            "en": ("€1,035.37", "€93.18", "€1,128.55", "€2,128.55", "€1,000.00", "€1,500.00"),
        }
        for taal, teksten in verwacht.items():
            html = _deel(
                "_overzicht_payment_card",
                taal,
                order=order,
                paid_payment=True,
                refund_state=staat,
                verschil=verschil,
                staff_level=40,
            )
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    def test_afrekenvenster(self) -> None:
        verwacht = {
            "nl": "Deze bestelling van € 1.128,55 staat op",
            "en": "This order of €1,128.55 is marked",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal):
                html = _deel(
                    "_modal_settlement",
                    taal,
                    order=SimpleNamespace(id=1, status="new", total=self.GROOT),
                    settlement_needed=True,
                    staff_level=40,
                )
                self.assertIn(tekst, html)

    def test_annuleervenster(self) -> None:
        verwacht = {"nl": "(€ 1.128,55)", "en": "(€1,128.55)"}
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal):
                html = _deel(
                    "_modal_cancel_order",
                    taal,
                    order=SimpleNamespace(id=1),
                    can_cancel=True,
                    paid_payment=True,
                    refund_state=SimpleNamespace(remaining=self.GROOT),
                    staff_level=40,
                )
                self.assertIn(tekst, html)
