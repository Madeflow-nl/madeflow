"""Statuslabels en meldingen van de factuurschermen in vier talen (BO04T102 en verder)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation

from orders.models import Invoice
from orders.services.invoice_reminders import STEP_LABELS, ReminderDecision
from orders.tests_language_hulp import BestellingTaalTestCase

LABELS = {
    "nl": {"paid": "Betaald", "overdue": "Te laat", "sent": "Open", "draft": "Concept"},
    "en": {"paid": "Paid", "overdue": "Overdue", "sent": "Open", "draft": "Draft"},
    "de": {"paid": "Bezahlt", "overdue": "Überfällig", "sent": "Offen", "draft": "Entwurf"},
    "fr": {"paid": "Payée", "overdue": "En retard", "sent": "Ouverte", "draft": "Brouillon"},
}
STAPPEN = {
    "nl": ("1e herinnering", "2e herinnering", "aanmaning klaarzetten"),
    "en": ("1st payment reminder", "2nd payment reminder", "prepare final reminder"),
    "de": ("1. Zahlungserinnerung", "2. Zahlungserinnerung", "Mahnung vorbereiten"),
    "fr": ("1er rappel de paiement", "2e rappel de paiement", "préparer la mise en demeure"),
}
FOUTEN = {
    "nl": ("Ongeldige JSON.", "Reden niet beschikbaar (geen logregel gevonden)."),
    "en": ("Invalid JSON.", "Reason not available (no log line found)."),
    "de": ("Ungültiges JSON.", "Grund nicht verfügbar (keine Protokollzeile gefunden)."),
    "fr": ("JSON invalide.", "Motif indisponible (aucune ligne de journal trouvée)."),
}


class FactuurTaalBasis(BestellingTaalTestCase):
    def maak_factuur(self, nummer: str, **extra: Any) -> Invoice:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": nummer,
            "invoice_date": date.today() - timedelta(days=40),
            "due_date": date.today() - timedelta(days=10),
            "total_excl_vat": Decimal("10.00"),
            "total_vat": Decimal("0.90"),
            "total_incl_vat": Decimal("10.90"),
            "recipient_snapshot": {"person": "Jan", "email": "jan@example.com"},
        }
        velden.update(extra)
        return Invoice.objects.create(**velden)


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurApiTaalTests(FactuurTaalBasis):
    def test_statuslabels_in_de_lijst_per_taal(self) -> None:
        nu = timezone.now()
        facturen = {
            "paid": self.maak_factuur("F-1", is_paid=True, sent_at=nu),
            "overdue": self.maak_factuur("F-2", sent_at=nu),
            "sent": self.maak_factuur("F-3", sent_at=nu, due_date=date.today() + timedelta(days=9)),
            "draft": self.maak_factuur("F-4"),
        }
        for taal, labels in LABELS.items():
            response = self.client_voor(taal).get(reverse("orders:invoice_list_api"))
            per_nummer = {i["invoice_number"]: i["status_label"] for i in response.json()["items"]}
            for status, factuur in facturen.items():
                with self.subTest(taal=taal, status=status):
                    self.assertEqual(per_nummer[factuur.invoice_number], labels[status])

    def test_stappen_van_de_automaat_per_taal(self) -> None:
        for taal, namen in STAPPEN.items():
            with translation.override(taal):
                gezien = (
                    str(STEP_LABELS[ReminderDecision.SEND_R1]),
                    str(STEP_LABELS[ReminderDecision.SEND_R2]),
                    str(STEP_LABELS[ReminderDecision.STAGE_DUNNING]),
                )
            self.assertEqual(gezien, namen, taal)

    def test_meldingen_van_detail_en_creditfactuur_per_taal(self) -> None:
        mislukt = self.maak_factuur("F-5", accounting_sync_status="failed", sent_at=timezone.now())
        for taal, (json_fout, geen_reden) in FOUTEN.items():
            client = self.client_voor(taal)
            kapot = client.post(
                reverse("orders:invoice_create_credit_note", args=[mislukt.pk]),
                data="{",
                content_type="application/json",
            )
            with self.subTest(taal=taal):
                self.assertEqual(json.loads(kapot.content)["error"], json_fout)
                pagina = " ".join(
                    client.get(reverse("orders:invoice_detail", args=[mislukt.pk]))
                    .content.decode()
                    .split()
                )
                self.assertIn(geen_reden, pagina)


WEIGERINGEN = {
    "nl": (
        "Factuur is al gemarkeerd als betaald.",
        "Geen e-mailadres gevonden in klantgegevens.",
        "Herinneringen kunnen alleen verstuurd worden voor openstaande facturen.",
        "Deze factuur is al betaald; er gaat geen aanmaning uit.",
        "Er staat nog geen aanmaning klaar voor deze factuur.",
    ),
    "en": (
        "The invoice is already marked as paid.",
        "No email address found in the customer details.",
        "Reminders can only be sent for outstanding invoices.",
        "This invoice is already paid; no final reminder will go out.",
        "No final reminder is ready for this invoice yet.",
    ),
    "de": (
        "Die Rechnung ist bereits als bezahlt markiert.",
        "Keine E-Mail-Adresse in den Kundendaten gefunden.",
        "Erinnerungen können nur für offene Rechnungen gesendet werden.",
        "Diese Rechnung ist bereits bezahlt; es geht keine Mahnung raus.",
        "Für diese Rechnung liegt noch keine Mahnung bereit.",
    ),
    "fr": (
        "La facture est déjà marquée comme payée.",
        "Aucune adresse e-mail trouvée dans les données du client.",
        "Les rappels ne peuvent être envoyés que pour les factures à encaisser.",
        "Cette facture est déjà payée ; aucune mise en demeure ne sera envoyée.",
        "Aucune mise en demeure n’est encore prête pour cette facture.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurActieWeigeringTaalTests(FactuurTaalBasis):
    def test_weigeringen_van_de_factuuracties_per_taal(self) -> None:
        betaald = self.maak_factuur("F-6", is_paid=True, sent_at=timezone.now())
        zonder_mail = self.maak_factuur("F-7", recipient_snapshot={"person": "Jan"})
        concept = self.maak_factuur("F-8")
        for taal, zinnen in WEIGERINGEN.items():
            client = self.client_voor(taal)
            antwoorden = (
                client.post(reverse("orders:invoice_mark_paid", args=[betaald.pk])),
                client.post(reverse("orders:invoice_send", args=[zonder_mail.pk])),
                client.post(reverse("orders:invoice_send_reminder", args=[concept.pk])),
                client.post(reverse("orders:invoice_send_dunning", args=[betaald.pk])),
                client.post(reverse("orders:invoice_send_dunning", args=[concept.pk])),
            )
            for antwoord, zin in zip(antwoorden, zinnen, strict=True):
                with self.subTest(taal=taal, zin=zin):
                    self.assertEqual(json.loads(antwoord.content)["error"], zin)
