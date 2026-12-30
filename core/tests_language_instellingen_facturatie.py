"""Instellingen, tabblad Facturatie in vier talen (BO08T093 e.v.).

Alleen weergavetekst: de instellingen, het factuurnummer en de standaardteksten op de factuur
zelf zijn niet geraakt.
"""

from __future__ import annotations

import re
from html import unescape

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from customers.models import Customer
from orders.tests_language_hulp import BestellingTaalTestCase

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Automatisch factureren<",
        "Facturen automatisch versturen",
        "Facturen worden als concept aangemaakt. Je reviewt en verstuurt ze zelf.",
        ">Facturatiedag<",
        "Op deze dag worden wekelijkse en tweewekelijkse facturen aangemaakt.",
        ">Maandag<",
        ">Factuurnummering<",
        ">Factuurprefix<",
        "Voorbeeld:<strong>KEK-2026-0001</strong>",
        ">Betalingstermijn<",
        "Vervaldatum = factuurdatum + dit aantal dagen",
        ">Betalingsherinneringen<",
        ">Herinneringen automatisch versturen<",
        "Uit. Onbetaalde facturen herinner je zelf via de knop in de facturenlijst.",
        ">1e herinnering<",
        ">Aantal dagen na de vervaldatum.<",
        ">Aanmaning klaarzetten<",
        ">Wettelijke gegevens op factuur<",
        ">Uit Bedrijfsgegevens<",
        "Deze gegevens verschijnen in de footer van elke factuur.",
        ">KVK nummer<",
        ">Niet ingesteld<",
        ">Tenaamstelling bankrekening<",
        "Naam zoals op uw bankrekening staat.",
        ">Pas aan in Bedrijfsgegevens<",
        ">Opslaan<",
        ">Annuleren<",
        ">Facturatie-overzicht<",
        "<strong>1</strong>klant<",
        "<strong>3</strong>klanten met account<",
        ">Wekelijks<",
    ),
    "en": (
        ">Automatic invoicing<",
        "Send invoices automatically",
        "Invoices are created as drafts. You review and send them yourself.",
        ">Invoicing day<",
        "Weekly and every-two-weeks invoices are created on this day.",
        ">Monday<",
        ">Invoice numbering<",
        ">Invoice prefix<",
        "Example:<strong>KEK-2026-0001</strong>",
        ">Payment term<",
        "Due date = invoice date + this number of days",
        ">Payment reminders<",
        ">Send reminders automatically<",
        "Off. You remind customers about unpaid invoices yourself using the button in the invoice list.",
        ">1st payment reminder<",
        ">Number of days after the due date.<",
        ">Prepare final reminder<",
        ">Legal details on invoice<",
        ">From Company details<",
        "These details appear in the footer of every invoice.",
        ">KvK number<",
        ">Not set<",
        ">Bank account holder name<",
        "Name as it appears on your bank account.",
        ">Edit in Company details<",
        ">Save<",
        ">Cancel<",
        ">Invoicing overview<",
        "<strong>1</strong>customer<",
        "<strong>3</strong>customers with account<",
        ">Weekly<",
    ),
    "de": (
        ">Automatische Rechnungsstellung<",
        "Rechnungen automatisch versenden",
        "Rechnungen werden als Entwurf erstellt. Du prüfst und versendest sie selbst.",
        ">Tag der Rechnungsstellung<",
        "An diesem Tag werden wöchentliche Rechnungen und Rechnungen im Zweiwochenrhythmus erstellt.",
        ">Montag<",
        ">Rechnungsnummerierung<",
        ">Rechnungspräfix<",
        "Beispiel:<strong>KEK-2026-0001</strong>",
        ">Zahlungsfrist<",
        "Fälligkeitsdatum = Rechnungsdatum + diese Anzahl Tage",
        ">Zahlungserinnerungen<",
        ">Erinnerungen automatisch versenden<",
        "Aus. Unbezahlte Rechnungen erinnerst du selbst über die Schaltfläche in der Rechnungsliste.",
        ">1. Zahlungserinnerung<",
        ">Anzahl Tage nach dem Fälligkeitsdatum.<",
        ">Mahnung vorbereiten<",
        ">Gesetzliche Angaben auf der Rechnung<",
        ">Aus den Firmendaten<",
        "Diese Angaben erscheinen in der Fußzeile jeder Rechnung.",
        ">KvK-Nummer<",
        ">Nicht festgelegt<",
        ">Kontoinhaber<",
        "Name, wie er auf deinem Bankkonto steht.",
        ">In den Firmendaten ändern<",
        ">Speichern<",
        ">Abbrechen<",
        ">Übersicht der Rechnungsstellung<",
        "<strong>1</strong>Kunde<",
        "<strong>3</strong>Kunden mit Konto<",
        ">Wöchentlich<",
    ),
    "fr": (
        ">Facturation automatique<",
        "Envoyer les factures automatiquement",
        "Les factures sont créées en brouillon. Vous les vérifiez et les envoyez vous-même.",
        ">Jour de facturation<",
        "Les factures hebdomadaires et celles émises toutes les deux semaines sont créées ce jour-là.",
        ">Lundi<",
        ">Numérotation des factures<",
        ">Préfixe des factures<",
        "Exemple :<strong>KEK-2026-0001</strong>",
        ">Délai de paiement<",
        "Date d’échéance = date de facture + ce nombre de jours",
        ">Rappels de paiement<",
        ">Envoyer les rappels automatiquement<",
        "Désactivés. Vous relancez vous-même les factures impayées avec le bouton de la liste des factures.",
        ">1er rappel de paiement<",
        ">Nombre de jours après la date d’échéance.<",
        ">Préparer la mise en demeure<",
        ">Mentions légales sur la facture<",
        ">Issues des informations de l’entreprise<",
        "Ces informations figurent dans le pied de page de chaque facture.",
        ">Numéro KvK<",
        ">Non défini<",
        ">Titulaire du compte bancaire<",
        "Nom tel qu’il figure sur votre compte bancaire.",
        ">Modifier dans Informations sur l’entreprise<",
        ">Enregistrer<",
        ">Annuler<",
        ">Aperçu de la facturation<",
        "<strong>1</strong>client<",
        "<strong>3</strong>clients avec compte<",
        ">Chaque semaine<",
    ),
}

FOUTEN: dict[str, tuple[str, str]] = {
    "nl": (
        "1e herinnering: kies 1 tot 365 dagen na de vervaldatum.",
        "Vul het aantal dagen in voor: 2e herinnering, aanmaning.",
    ),
    "en": (
        "1st payment reminder: choose 1 to 365 days after the due date.",
        "Enter the number of days for: 2nd payment reminder, final reminder.",
    ),
    "de": (
        "1. Zahlungserinnerung: Wähle 1 bis 365 Tage nach dem Fälligkeitsdatum.",
        "Gib die Anzahl Tage ein für: 2. Zahlungserinnerung, Mahnung.",
    ),
    "fr": (
        "1er rappel de paiement : choisissez de 1 à 365 jours après la date d’échéance.",
        "Saisissez le nombre de jours pour : 2e rappel de paiement, mise en demeure.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenFacturatieTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "facturatie"})
        self.tenant.invoice_prefix = "KEK"
        self.tenant.save()
        for i, frequentie in enumerate(("weekly", "weekly")):
            user = User.objects.create_user(username=f"klant{i}@test.com")
            klant = Customer.objects.create(
                tenant=self.tenant, name=f"Klant {i}", email=f"klant{i}@test.com"
            )
            CustomerAccount.objects.create(
                user=user,
                customer=klant,
                tenant=self.tenant,
                is_active=True,
                invoice_frequency=frequentie,
            )
        user = User.objects.create_user(username="klant9@test.com")
        klant = Customer.objects.create(tenant=self.tenant, name="Klant 9", email="klant9@test.com")
        CustomerAccount.objects.create(
            user=user,
            customer=klant,
            tenant=self.tenant,
            is_active=True,
            invoice_frequency="manual",
        )

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def test_tab_per_taal(self) -> None:
        self.tenant.payment_reminders_enabled_at = None
        self.tenant.save()
        alle_nl = set(TEKSTEN["nl"])
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, taal)
            if taal != "nl":
                for nl in alle_nl - set(teksten) - {">Maandag<"}:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_een_klant_enkelvoud_en_aan_sinds(self) -> None:
        self.tenant.payment_reminders_enabled_at = timezone.now()
        self.tenant.save()
        verwacht = {
            "nl": "Aan sinds ",
            "en": "On since ",
            "de": "Eingeschaltet seit ",
            "fr": "Activés depuis le ",
        }
        for taal, tekst in verwacht.items():
            self.assertIn(tekst, self._html(taal), taal)

    def test_formulierfouten_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            antwoord = client.post(
                self.url,
                {"invoice_prefix": "KEK", "reminder_1_days_after_due": "0"},
                follow=True,
            )
            self.assertIn(FOUTEN[taal][0], unescape(self._toast(antwoord.content.decode())), taal)
            antwoord = client.post(
                self.url,
                {
                    "invoice_prefix": "KEK",
                    "payment_reminders_enabled": "on",
                    "reminder_1_days_after_due": "7",
                },
                follow=True,
            )
            self.assertIn(FOUTEN[taal][1], unescape(self._toast(antwoord.content.decode())), taal)
