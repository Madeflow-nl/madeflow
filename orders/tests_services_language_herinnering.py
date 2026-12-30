"""Betalingsherinnering: onderwerp, preheader en banner in de mailtaal (trede 1 en 2: 76T013); de
aanmaning (trede 3) sinds 76T022 ook, met zinnen, datums en meervoud (besluit productowner 2026-11-18)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers_invoice import render_invoice_reminder
from notifications.email_queue.render_language import presentatietaal
from orders.models import Invoice
from orders.services.invoice_reminders import reminder_subject

# Onderwerp (ook preheader) | banner, per trede
KOP = {
    1: {
        "nl": "Betalingsherinnering factuur F-9|Betalingsherinnering",
        "en": "Payment reminder for invoice F-9|Payment reminder",
        "de": "Zahlungserinnerung zur Rechnung F-9|Zahlungserinnerung",
        "fr": "Rappel de paiement pour la facture F-9|Rappel de paiement",
    },
    2: {
        "nl": "Tweede betalingsherinnering factuur F-9|Tweede betalingsherinnering",
        "en": "Second payment reminder for invoice F-9|Second payment reminder",
        "de": "Zweite Zahlungserinnerung zur Rechnung F-9|Zweite Zahlungserinnerung",
        "fr": "Deuxième rappel de paiement pour la facture F-9|Deuxième rappel de paiement",
    },
}
# Onderwerp (ook preheader) | banner | zinnen van de aanmaning, per taal (76T022)
AANMANING = {
    "nl": (
        "Aanmaning factuur F-9",
        "Aanmaning",
        "Ondanks onze eerdere herinneringen hebben wij factuur F-9 van 8 oktober 2026, ter hoogte"
        " van EUR 10,83, nog niet betaald ontvangen.",
        "De vervaldatum (22 oktober 2026) is inmiddels 10 dagen verstreken. Wij verzoeken je het"
        " openstaande bedrag binnen 14 dagen na dagtekening van deze aanmaning te voldoen.",
        "Heeft je betaling deze aanmaning gekruist? Dan kun je deze mail als niet verzonden"
        " beschouwen.",
    ),
    "en": (
        "Final payment reminder, invoice F-9",
        "Final reminder",
        "Despite our previous reminders, we have not yet received payment of invoice F-9 dated"
        " 8 October 2026, amounting to EUR 10.83.",
        "The due date (22 October 2026) passed 10 days ago. We ask you to pay the outstanding"
        " amount within 14 days of the date of this reminder.",
        "If your payment and this reminder have crossed, please disregard this email.",
    ),
    "de": (
        "Mahnung zur Rechnung F-9",
        "Mahnung",
        "Trotz unserer bisherigen Erinnerungen haben wir die Zahlung für die Rechnung F-9 vom"
        " 8. Oktober 2026 über EUR 10,83 noch nicht erhalten.",
        "Das Fälligkeitsdatum (22. Oktober 2026) ist inzwischen seit 10 Tagen überschritten.",
    ),
    "fr": (
        "Dernier rappel : facture F-9",
        "Dernier rappel",
        "Malgré nos précédents rappels, nous n’avons toujours pas reçu le paiement de la facture"
        " F-9 du 8 octobre 2026, d’un montant de 10,83 EUR.",
        "La date d’échéance (22 octobre 2026) est dépassée depuis 10 jours.",
        "Si votre paiement a croisé ce rappel, veuillez ne pas tenir compte de cet e-mail.",
    ),
}


def _plat(html: str) -> str:  # witruimte samenvoegen
    return re.sub(r"\s+", " ", html)


class HerinneringTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-9",
            invoice_date=timezone.localdate() - timedelta(days=24),
            due_date=timezone.localdate() - timedelta(days=10),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.83"),
            total_incl_vat=Decimal("10.83"),
            recipient_snapshot={"person": "Test Klant", "email": "klant@example.com"},
            sent_at=timezone.now(),
        )

    def _render(self, taal: str, trede: int) -> tuple[str, str, str]:
        Invoice.objects.filter(pk=self.invoice.pk).update(language=taal)
        ids = {"invoice_id": self.invoice.pk, "reminder_stage": trede}
        with presentatietaal(taal):  # zoals de wachtrij (render_in_mail_language)
            onderwerp, html, tekst, _van = render_invoice_reminder(self.tenant.pk, ids)
        return onderwerp, _plat(html), tekst

    def test_trede_1_en_2_kop_in_de_mailtaal(self) -> None:
        for trede, talen in KOP.items():
            for taal, regel in talen.items():
                onderwerp, banner = regel.split("|")
                with self.subTest(trede=trede, taal=taal):
                    kop, html, _tekst = self._render(taal, trede)
                    self.assertEqual(kop, onderwerp)
                    self.assertIn(f"> {onderwerp} &zwnj;", html)  # preheader
                    self.assertIn(f" {banner} </div>", html)
                    self.assertIn(f'<html lang="{taal}"', html)

    def test_aanmaning_in_de_mailtaal(self) -> None:
        Invoice.objects.filter(pk=self.invoice.pk).update(
            invoice_date=date(2026, 10, 8), due_date=date(2026, 10, 22)
        )
        for taal, (onderwerp, banner, *zinnen) in AANMANING.items():
            with (
                self.subTest(taal=taal),
                patch("django.utils.timezone.localdate", return_value=date(2026, 11, 1)),
            ):
                kop, html, tekst = self._render(taal, 3)
                self.assertEqual(kop, onderwerp)
                self.assertIn(f"> {onderwerp} &zwnj;", html)  # preheader
                self.assertIn(f" {banner} </div>", html)
                self.assertIn(f'<html lang="{taal}"', html)
                self.assertNotIn('lang="nl"', html.replace('<html lang="nl"', ""))
                for zin in zinnen:
                    self.assertIn(zin, html)
                    self.assertIn(zin, " ".join(tekst.split()))
                if taal != "nl":
                    for nl in AANMANING["nl"][2:]:
                        self.assertNotIn(nl, html + tekst)

    def test_aanmaning_met_een_dag_enkelvoud(self) -> None:
        """NL-fix: bij precies één dag te laat "1 dag", niet "1 dagen" (meervoud, 76T022)."""
        Invoice.objects.filter(pk=self.invoice.pk).update(
            due_date=timezone.localdate() - timedelta(days=1)
        )
        verwacht = {
            "nl": " is inmiddels 1 dag verstreken.",
            "en": " passed 1 day ago.",
            "de": " seit 1 Tag überschritten.",
            "fr": " dépassée depuis 1 jour.",
        }
        for taal, zin in verwacht.items():
            with self.subTest(taal=taal):
                _kop, html, tekst = self._render(taal, 3)
                self.assertIn(zin, html)
                self.assertIn(zin, tekst)

    def test_bedrag_in_de_getalnotatie_van_de_mailtaal(self) -> None:
        """Fix 76T023: elk bedrag in herinnering en aanmaning; NL met komma ("10,83", besluit 2a, 76T024)."""
        Invoice.objects.filter(pk=self.invoice.pk).update(total_incl_vat=Decimal("1234.50"))
        verwacht = {
            "nl": ("EUR 1234,50", "ter hoogte van EUR 1234,50"),
            "en": ("EUR 1,234.50", "amounting to EUR 1,234.50"),
            "de": ("EUR 1.234,50", "über EUR 1.234,50"),
            "fr": ("EUR 1\u00a0234,50", "d’un montant de 1\u00a0234,50 EUR"),
        }
        for taal, (regel, zin) in verwacht.items():
            for trede in (1, 2, 3):
                with self.subTest(taal=taal, trede=trede):
                    _kop, html, tekst = self._render(taal, trede)
                    self.assertIn(f"{_plat(regel)}</td>", html)  # _plat maakt van nbsp een spatie
                    self.assertIn(f": {regel}", tekst)
                    if trede == 3:
                        self.assertIn(_plat(zin), html)
                        self.assertIn(zin, tekst)

    def test_onderwerp_volgt_de_actieve_taal(self) -> None:
        with presentatietaal("de"):
            self.assertEqual(reminder_subject(self.invoice, 1), KOP[1]["de"].split("|")[0])
            self.assertEqual(reminder_subject(self.invoice, 3), "Mahnung zur Rechnung F-9")
        self.assertEqual(reminder_subject(self.invoice, 2), KOP[2]["nl"].split("|")[0])
