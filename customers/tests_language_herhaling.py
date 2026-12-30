"""De kaart Herhaal-afspraken op de klantpagina in vier talen (BO06T018)."""

from __future__ import annotations

from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from customers.tests_language_hulp import KlantTaalTestCase
from customers.tests_recurring_admin import _make_template_order
from recurring_orders.models import OrderSchedule

LEEG = {
    "nl": ("Herhaal-afspraken", "Geen actieve herhaal-afspraken voor deze klant."),
    "en": ("Recurring orders", "No active recurring orders for this customer."),
    "de": ("Wiederkehrende Bestellungen", "Keine aktiven wiederkehrenden Bestellungen"),
    "fr": ("Commandes récurrentes", "Aucune commande récurrente active pour ce client."),
}
KOLOMMEN = {
    "nl": (
        "Volgende run",
        "Nog niets klaar",
        "Elke 7 dagen",
        "Klant zelf",
        ">Pauzeren<",
        "Pauzeer tot en met",
    ),
    "en": (
        "Next run",
        "Nothing ready yet",
        "Every 7 days",
        "Customer themselves",
        ">Pause<",
        "Pause until a date",
    ),
    "de": (
        "Nächster Lauf",
        "Noch nichts bereit",
        "Alle 7 Tage",
        "Kunde selbst",
        ">Pausieren<",
        "einschließlich eines Datums",
    ),
    "fr": (
        "Prochaine exécution",
        "Rien de prêt pour l’instant",
        "Tous les 7 jours",
        "Le client lui-même",
        ">Mettre en pause<",
        "jusqu’à une date incluse",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class HerhaalKaartTests(KlantTaalTestCase):
    def test_lege_staat_per_taal(self) -> None:
        klant = self.maak_klant()
        for taal, regels in LEEG.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                with self.subTest(taal=taal, nl=True):
                    self.assertNotIn("Herhaal-afspraken", html)

    def test_afspraak_per_taal(self) -> None:
        klant = self.maak_klant()
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=klant,
            template_order=_make_template_order(self.tenant, klant),
            frequency="custom_interval",
            interval_days=7,
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        for taal, regels in KOLOMMEN.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in KOLOMMEN["nl"][:4]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


BESTELLINGEN = {
    "nl": (
        "Bestellingen filteren",
        "Export overzicht",
        "Bestellingen (op afhaaldatum)",
        "Mailsoort",
        "Review-verzoek",
        "geen account",
    ),
    "en": (
        "Filter orders",
        "Export overview",
        "Orders (by collection date)",
        "Email type",
        "Review request",
        "no account",
    ),
    "de": (
        "Bestellungen filtern",
        "Übersicht exportieren",
        "Bestellungen (nach Abholdatum)",
        "E-Mail-Art",
        "Bewertungsanfrage",
        "kein Konto",
    ),
    "fr": (
        "Filtrer les commandes",
        "Exporter l’aperçu",
        "Commandes (par date de retrait)",
        "Type d’e-mail",
        "Demande d’avis",
        "pas de compte",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BestellingenEnMailvoorkeurenTests(KlantTaalTestCase):
    def test_tab_bestellingen_en_mailvoorkeuren_per_taal(self) -> None:
        klant = self.maak_klant()
        for taal, regels in BESTELLINGEN.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in BESTELLINGEN["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


MAILS = {
    "nl": (
        "Mail-historie",
        "Bron: Mailgun webhooks",
        "Alle types",
        "Alleen mislukt",
        "Gerelateerd",
        "Factuur #7",
        "1 event<",
    ),
    "en": (
        "Email history",
        "Source: Mailgun webhooks",
        "All types",
        "Failed only",
        "Related",
        "Invoice #7",
        "1 event<",
    ),
    "de": (
        "E-Mail-Verlauf",
        "Quelle: Mailgun-Webhooks",
        "Alle Typen",
        "Nur fehlgeschlagene",
        "Zugehörig",
        "Rechnung #7",
        "1 Ereignis<",
    ),
    "fr": (
        "Historique des e-mails",
        "Source : webhooks Mailgun",
        "Tous les types",
        "Échecs uniquement",
        "Associé",
        "Facture #7",
        "1 événement<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class MailHistorieTests(KlantTaalTestCase):
    def test_mailhistorie_per_taal(self) -> None:
        from notifications.models import EmailDeliveryLog

        klant = self.maak_klant()
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email=klant.email,
            sender_domain="mail.example.com",
            email_type="order_confirmation",
            invoice_id=7,
        )
        for taal, regels in MAILS.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in MAILS["nl"][:6]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_zonder_adres_per_taal(self) -> None:
        klant = self.maak_klant(email="")
        verwacht = {
            "nl": "mail-historie is niet beschikbaar",
            "en": "email history is not available",
            "de": "der E-Mail-Verlauf ist nicht verfügbar",
            "fr": "l’historique des e-mails n’est pas disponible",
        }
        for taal, tekst in verwacht.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            with self.subTest(taal=taal):
                self.assertIn(tekst, html)
