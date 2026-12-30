"""De kaart Facturatie en betaling en de instellingen daarvoor in vier talen (BO06T023 en verder)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from accounts.forms import CustomerAccountSettingsForm
from accounts.models import CustomerAccount
from accounts.services.override_query import deviating_fields
from customers.tests_language_hulp import KlantTaalTestCase

LABELS = {
    "nl": ("Op rekening kopen", "Korting (%)"),
    "en": ("Buy on account", "Discount (%)"),
    "de": ("Auf Rechnung kaufen", "Rabatt (%)"),
    "fr": ("Acheter sur facture", "Réduction (%)"),
}
HULP = {
    "nl": "Persoonlijke korting bovenop de prijscategorie",
    "en": "Personal discount on top of the price category",
    "de": "Persönlicher Rabatt zusätzlich zur Preiskategorie",
    "fr": "Réduction personnelle en plus de la catégorie de prix",
}


@override_settings(ALLOWED_HOSTS=["*"])
class FacturatieInstellingenTests(KlantTaalTestCase):
    def _account(self) -> tuple[int, CustomerAccount]:
        klant = self.maak_klant()
        gebruiker = User.objects.create_user(username="webshopklant", password="x")  # noqa: S106
        account = CustomerAccount.objects.create(
            user=gebruiker, customer=klant, tenant=self.tenant, is_active=True
        )
        return klant.pk, account

    def test_rijen_per_taal(self) -> None:
        klant_id, _ = self._account()
        for taal, regels in LABELS.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant_id]))
            for regel in regels + (HULP[taal],):
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in LABELS["nl"][1:] + (HULP["nl"],):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_formulierlabel_en_afwijkingen_per_taal(self) -> None:
        _, account = self._account()
        account.fulfilment_mode_override = "pickup_only"
        account.save()
        verwacht = {
            "nl": ("Korting (%)", "Bezorgmodus"),
            "en": ("Discount (%)", "Delivery mode"),
            "de": ("Rabatt (%)", "Lieferart"),
            "fr": ("Réduction (%)", "Mode de livraison"),
        }
        for taal, (label, afwijking) in verwacht.items():
            with translation.override(taal):
                formulier = CustomerAccountSettingsForm(field_name="discount_percentage")
                with self.subTest(taal=taal):
                    self.assertEqual(str(formulier.fields["value"].label), label)
                    self.assertIn(afwijking, deviating_fields(account))


KAART = {
    "nl": ("Facturatie & betaling", ">Facturatie<", ">geen toeslag<", " Uit "),
    "en": ("Invoicing & payment", ">Invoicing<", ">no surcharge<", " Off "),
    "de": ("Rechnungsstellung & Zahlung", ">Rechnungsstellung<", ">kein Zuschlag<", " Aus "),
    "fr": ("Facturation & paiement", ">Facturation<", ">aucun supplément<", " Désactivé "),
}

MODAL = {
    "nl": ("Hoe factureren we deze klant?", "Concept klaarzetten", "Jij verstuurt 'm zelf."),
    "en": ("How do we invoice this customer?", "Prepare draft", "You send it yourself."),
    "de": (
        "Wie stellen wir diesem Kunden Rechnungen?",
        "Entwurf bereitstellen",
        "Du versendest sie selbst.",
    ),
    "fr": (
        "Comment facturons-nous ce client ?",
        "Préparer un brouillon",
        "Vous l’envoyez vous-même.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class FacturatieKaartTests(KlantTaalTestCase):
    def test_kaart_per_taal(self) -> None:
        klant = self.maak_klant()
        gebruiker = User.objects.create_user(username="webshopklant", password="x")  # noqa: S106
        CustomerAccount.objects.create(
            user=gebruiker, customer=klant, tenant=self.tenant, is_active=True
        )
        for taal, regels in KAART.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels + MODAL[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in KAART["nl"][:3] + MODAL["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


CHIP = {
    "nl": (
        "concept, wekelijks op 05-01-2027",
        "handmatig",
        "Factuur automatisch versturen vereist een e-mailadres",
    ),
    "en": (
        "draft, weekly on 05-01-2027",
        "manual",
        "Sending invoices automatically requires an email address",
    ),
    "de": (
        "Entwurf, wöchentlich am 05-01-2027",
        "manuell",
        "Das automatische Senden von Rechnungen setzt eine E-Mail-Adresse",
    ),
    "fr": (
        "brouillon, chaque semaine le 05-01-2027",
        "manuel",
        "L’envoi automatique des factures nécessite une adresse e-mail",
    ),
}


class FacturatieMeldingenTests(KlantTaalTestCase):
    def test_chip_en_blokkade_per_taal(self) -> None:
        from datetime import date

        from accounts.services.facturatie_mode import (
            FacturatieMode,
            auto_send_blocker,
            build_facturatie_chip,
        )

        for taal, (concept, hand, blokkade) in CHIP.items():
            with translation.override(taal), self.subTest(taal=taal):
                chip = build_facturatie_chip(
                    mode=FacturatieMode.CONCEPT,
                    frequency="weekly",
                    next_invoice_date=date(2027, 1, 5),
                    tenant_auto_send_on=True,
                )
                self.assertEqual(chip["text"], concept)
                handmatig = build_facturatie_chip(
                    mode=FacturatieMode.HAND,
                    frequency="manual",
                    next_invoice_date=None,
                    tenant_auto_send_on=True,
                )
                self.assertEqual(handmatig["text"], hand)
                self.assertIn(blokkade, str(auto_send_blocker(True, False)))
