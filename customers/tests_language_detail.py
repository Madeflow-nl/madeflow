"""De klantpagina (kop, tabbladen, overzicht) in vier talen (BO06T006 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from customers.tests_language_hulp import KlantTaalTestCase

KADER = {
    "nl": (
        "Terug naar klantoverzicht",
        "Klant verwijderen",
        "Geen e-mailadres",
    ),
    "en": (
        "Back to customer overview",
        "Delete customer",
        "No email address",
    ),
    "de": (
        "Zurück zur Kundenübersicht",
        "Kunde löschen",
        "Keine E-Mail-Adresse",
    ),
    "fr": (
        "Retour à l’aperçu des clients",
        "Supprimer le client",
        "Aucune adresse e-mail",
    ),
}
HERO = {
    "nl": ("Lifetime", "Te laat", "Openstaand", "Adres weer geldig markeren", "Ongeldig<"),
    "en": ("Lifetime", "Overdue", "Outstanding", "Mark address valid again", "Invalid<"),
    "de": (
        "Gesamtumsatz",
        "Überfällig",
        "Offen",
        "Adresse wieder als gültig markieren",
        "Ungültig<",
    ),
    "fr": (
        "Total cumulé",
        "En retard",
        "À encaisser",
        "Marquer l’adresse comme valide",
        "Invalide<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantpaginaKaderTests(KlantTaalTestCase):
    def test_kader_en_kop_per_taal(self) -> None:
        klant = self.maak_klant(email="geen-adres@example.com", email_invalid=True)
        klant_zonder = self.maak_klant(name="Bram Proef", email="")
        for taal in KADER:
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            zonder = self.pagina(taal, reverse("customers:detail", args=[klant_zonder.pk]))
            for regel in KADER[taal][:2] + HERO[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            with self.subTest(taal=taal, regel=KADER[taal][2]):
                self.assertIn(KADER[taal][2], zonder)
            if taal != "nl":
                for tekst in KADER["nl"] + HERO["nl"][1:]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html + zonder)


TABS = {
    "nl": (
        "Klantprofiel secties",
        "Overzicht",
        "Instellingen",
        "Bestellingen",
        "Facturen",
        "Mail",
        "Tijdlijn",
    ),
    "en": (
        "Customer profile sections",
        "Overview",
        "Settings",
        "Orders",
        "Invoices",
        "Email",
        "Timeline",
    ),
    "de": (
        "Abschnitte des Kundenprofils",
        "Übersicht",
        "Einstellungen",
        "Bestellungen",
        "Rechnungen",
        "E-Mail",
        "Zeitverlauf",
    ),
    "fr": (
        "Sections du profil client",
        "Aperçu",
        "Paramètres",
        "Commandes",
        "Factures",
        "E-mail",
        "Chronologie",
    ),
}
OVERZICHT = {
    "nl": (
        "Recente bestellingen",
        "Bestelling ID",
        "Deze klant heeft nog geen bestellingen.",
        "wat er met deze klant gebeurde",
        "Alleen wat misging",
        "Aangepast",
        "Deze maand",
    ),
    "en": (
        "Recent orders",
        "Order ID",
        "This customer has no orders yet.",
        "what happened to this customer",
        "Only what went wrong",
        "Custom",
        "This month",
    ),
    "de": (
        "Letzte Bestellungen",
        "Bestell-ID",
        "Dieser Kunde hat noch keine Bestellungen.",
        "was mit diesem Kunden passiert ist",
        "Nur was schiefging",
        "Benutzerdefiniert",
        "Diesen Monat",
    ),
    "fr": (
        "Commandes récentes",
        "ID de commande",
        "Ce client n’a pas encore de commandes.",
        "ce qui est arrivé à ce client",
        "Uniquement ce qui a échoué",
        "Personnalisée",
        "Ce mois-ci",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantpaginaTabsTests(KlantTaalTestCase):
    def test_tabbladen_en_overzicht_per_taal(self) -> None:
        klant = self.maak_klant()
        for taal in TABS:
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in TABS[taal] + OVERZICHT[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ("Klantprofiel secties", "Recente bestellingen", "Alleen wat misging"):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


GEGEVENS = {
    "nl": (
        "Klantgegevens bewerken",
        "Bedrijf & contact",
        "Contactpersoon",
        'for="edit-price-category">Klantgroep<',
        'placeholder="Bedrijf (optioneel)"',
        "Interne notities",
        "Notitie toevoegen…",
    ),
    "en": (
        "Edit customer details",
        "Company & contact",
        "Contact person",
        'for="edit-price-category">Customer group<',
        'placeholder="Company (optional)"',
        "Internal notes",
        "Add a note…",
    ),
    "de": (
        "Kundendaten bearbeiten",
        "Firma & Kontakt",
        "Ansprechpartner",
        'for="edit-price-category">Kundengruppe<',
        'placeholder="Firma (optional)"',
        "Interne Notizen",
        "Notiz hinzufügen…",
    ),
    "fr": (
        "Modifier les informations du client",
        "Entreprise & contact",
        "Personne de contact",
        'for="edit-price-category">Groupe de clients<',
        'placeholder="Entreprise (facultatif)"',
        "Notes internes",
        "Ajouter une note…",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantgegevensTests(KlantTaalTestCase):
    def test_klantgegevens_en_notities_per_taal(self) -> None:
        klant = self.maak_klant(company_name="Proefbedrijf BV")
        for taal in GEGEVENS:
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in GEGEVENS[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            with self.subTest(taal=taal, gegeven="bedrijfsnaam"):
                self.assertIn("Proefbedrijf BV", html)
            if taal != "nl":
                for tekst in GEGEVENS["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


KLANTGROEP = {
    "nl": (
        "Defaults voor deze klantgroep",
        "Alleen afhalen",
        "Minimaal bestelbedrag",
        "Besteltijd (dagen vooraf)",
        "3 dagen",
        "Prijzen incl. BTW",
        "Klantgroep wijzig je via",
    ),
    "en": (
        "Defaults for this customer group",
        "Collection only",
        "Minimum order amount",
        "Order lead time (days ahead)",
        "3 days",
        "Prices incl. VAT",
        "You change the customer group via",
    ),
    "de": (
        "Standardwerte dieser Kundengruppe",
        "Nur Abholung",
        "Mindestbestellwert",
        "Bestellvorlauf (Tage im Voraus)",
        "3 Tage",
        "Preise inkl. MwSt.",
        "Die Kundengruppe änderst du über",
    ),
    "fr": (
        "Valeurs par défaut de ce groupe de clients",
        "Retrait uniquement",
        "Montant minimum de commande",
        "Délai de commande (jours à l’avance)",
        "3 jours",
        "Prix TVA comprise",
        "Vous modifiez le groupe de clients via",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantgroepKaartTests(KlantTaalTestCase):
    def test_klantgroep_per_taal(self) -> None:
        self.price_category.fulfilment_mode = "pickup_only"
        self.price_category.order_cutoff_days = 3
        self.price_category.save()
        klant = self.maak_klant(price_category=self.price_category)
        for taal in KLANTGROEP:
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in KLANTGROEP[taal][:6]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            with self.subTest(taal=taal, regel=KLANTGROEP[taal][6]):
                self.assertIn(KLANTGROEP[taal][6], html)
            if taal != "nl":
                for tekst in (
                    "Defaults voor deze klantgroep",
                    "Minimaal bestelbedrag",
                    "Prijzen incl. BTW",
                    "Klantgroep wijzig je via",
                ):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


FACTUREN_ACCOUNT = {
    "nl": (
        "Geen facturen voor deze klant.",
        "Deze klant heeft nog geen webshop-login.",
        "Webshop-account aanmaken",
    ),
    "en": (
        "No invoices for this customer.",
        "This customer has no online shop login yet.",
        "Create online shop account",
    ),
    "de": (
        "Keine Rechnungen für diesen Kunden.",
        "Dieser Kunde hat noch keinen Onlineshop-Login.",
        "Onlineshop-Konto anlegen",
    ),
    "fr": (
        "Aucune facture pour ce client.",
        "Ce client n’a pas encore d’identifiant pour la boutique en ligne.",
        "Créer un compte pour la boutique en ligne",
    ),
}
ACTIEF = {
    "nl": (
        "Webshop-login <strong>actief</strong>",
        "sinds ",
        "Wachtwoord-reset versturen",
        "Account deactiveren",
    ),
    "en": (
        "Online shop login <strong>active</strong>",
        "since ",
        "Send password reset",
        "Deactivate account",
    ),
    "de": (
        "Onlineshop-Login <strong>aktiv</strong>",
        "seit ",
        "Passwort-Reset senden",
        "Konto deaktivieren",
    ),
    "fr": (
        "Identifiant de la boutique en ligne <strong>actif</strong>",
        "depuis le ",
        "Envoyer la réinitialisation du mot de passe",
        "Désactiver le compte",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class FacturenEnAccountTests(KlantTaalTestCase):
    def test_zonder_account_en_facturen_per_taal(self) -> None:
        klant = self.maak_klant()
        for taal, regels in FACTUREN_ACCOUNT.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in FACTUREN_ACCOUNT["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_met_account_per_taal(self) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        klant = self.maak_klant()
        gebruiker = User.objects.create_user(username="webshopklant", password="x")  # noqa: S106
        CustomerAccount.objects.create(
            user=gebruiker, customer=klant, tenant=self.tenant, is_active=True
        )
        for taal, regels in ACTIEF.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ACTIEF["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


INSTELLINGEN = {
    "nl": (
        "Bestel- en betaalinstellingen",
        "volgt klantgroep",
        "Dag kiezen bij bezorgen",
        "Besteltijd dagen vooraf",
        "Kiest deze klant bij bezorgen zelf een dag",
        "Individuele producten kunnen een langere besteltijd hebben",
    ),
    "en": (
        "Order and payment settings",
        "follows customer group",
        "Choose a day for delivery",
        "Order lead time in days",
        "Does this customer pick a day for delivery",
        "Individual products can have a longer order lead time",
    ),
    "de": (
        "Bestell- und Zahlungseinstellungen",
        "folgt Kundengruppe",
        "Tag bei Lieferung wählen",
        "Bestellvorlauf in Tagen",
        "Wählt dieser Kunde bei Lieferung selbst einen Tag",
        "Einzelne Produkte können einen längeren Bestellvorlauf haben",
    ),
    "fr": (
        "Paramètres de commande et de paiement",
        "suit le groupe de clients",
        "Choisir un jour pour la livraison",
        "Délai de commande en jours",
        "Ce client choisit",
        "Certains produits peuvent avoir un délai de commande plus long",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenKaartTests(KlantTaalTestCase):
    def test_overrides_per_taal(self) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        klant = self.maak_klant()
        gebruiker = User.objects.create_user(username="webshopklant", password="x")  # noqa: S106
        CustomerAccount.objects.create(
            user=gebruiker, customer=klant, tenant=self.tenant, is_active=True
        )
        for taal, regels in INSTELLINGEN.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in INSTELLINGEN["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


MODAL = {
    "nl": ("%(label)s aanpassen", "Categorie-instelling", "Woensdag", "Klant kiest een dag"),
    "en": ("Change %(label)s", "Customer group setting", "Wednesday", "Customer picks a day"),
    "de": ("%(label)s ändern", "Einstellung der Kundengruppe", "Mittwoch", "Kunde wählt einen Tag"),
    "fr": (
        "Modifier %(label)s",
        "Paramètre du groupe de clients",
        "Mercredi",
        "Le client choisit un jour",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenModalTests(KlantTaalTestCase):
    def test_modal_per_taal(self) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        klant = self.maak_klant()
        gebruiker = User.objects.create_user(username="webshopklant", password="x")  # noqa: S106
        CustomerAccount.objects.create(
            user=gebruiker, customer=klant, tenant=self.tenant, is_active=True
        )
        for taal, regels in MODAL.items():
            html = self.pagina(taal, reverse("customers:detail", args=[klant.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in MODAL["nl"]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
