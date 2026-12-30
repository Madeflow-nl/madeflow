"""Klant aanmaken en klantgegevens opslaan in vier talen (BO06T042 en verder)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse
from django.utils.html import escapejs

from customers.tests_language_hulp import KlantTaalTestCase

PAGINA = {
    "nl": (
        "Vul de gegevens in. Een account kun je nu of later aanmaken.",
        "Interne notitie (optioneel)",
        "Direct een account voor de webshop aanmaken",
        "Zorg dat hierboven een e-mailadres is ingevuld bij Klantgegevens.",
        "Mag op rekening bestellen",
        "Klant aanmaken",
        "Open deze klant",
        'aria-label="Kruimelpad"',
    ),
    "en": (
        "Fill in the details. You can create an account now or later.",
        "Internal note (optional)",
        "Create an online shop account right away",
        "Make sure an email address is filled in above under Customer details.",
        "Can order on account",
        "Create customer",
        "Open this customer",
        'aria-label="Breadcrumb"',
    ),
    "de": (
        "Fülle die Daten aus. Ein Konto kannst du jetzt oder später anlegen.",
        "Interne Notiz (optional)",
        "Direkt ein Onlineshop-Konto anlegen",
        "Achte darauf, dass oben bei Kundendaten eine E-Mail-Adresse eingetragen ist.",
        "Darf auf Rechnung bestellen",
        "Kunden anlegen",
        "Diesen Kunden öffnen",
        'aria-label="Brotkrümelnavigation"',
    ),
    "fr": (
        "Renseignez les informations. Vous pouvez créer un compte maintenant ou plus tard.",
        "Note interne (facultatif)",
        "Créer tout de suite un compte pour la boutique en ligne",
        "Veillez à renseigner une adresse e-mail plus haut, sous Informations du client.",
        "Peut commander sur facture",
        "Créer le client",
        "Ouvrir ce client",
        'aria-label="Fil d’Ariane"',
    ),
}
# De twee vragen staan in een Alpine-expressie en zijn daar met escapejs ingevuld.
VRAAG = {
    "nl": ("Bedoel je deze klant?", "Bedoel je een van deze klanten?"),
    "en": ("Do you mean this customer?", "Do you mean one of these customers?"),
    "de": ("Meinst du diesen Kunden?", "Meinst du einen dieser Kunden?"),
    "fr": ("Voulez-vous dire ce client ?", "Voulez-vous dire l’un de ces clients ?"),
}
DUBBEL = {
    "nl": "Er bestaat al een klant met dit e-mailadres.",
    "en": "A customer with this email address already exists.",
    "de": "Es gibt bereits einen Kunden mit dieser E-Mail-Adresse.",
    "fr": "Un client avec cette adresse e-mail existe déjà.",
}
ACCOUNT_ZONDER_MAIL = {
    "nl": "E-mailadres is verplicht voor account aanmaken.",
    "en": "Email address is required to create an account.",
    "de": "Für das Anlegen eines Kontos ist eine E-Mail-Adresse erforderlich.",
    "fr": "L’adresse e-mail est obligatoire pour créer un compte.",
}
AANGEMAAKT = {
    "nl": "Klant aangemaakt met account voor {email}. Verstuur de welkomstmail via het account-tabblad.",
    "en": "Customer created with an account for {email}. Send the welcome email via the account tab.",
    "de": "Kunde mit Konto für {email} angelegt. Sende die Willkommens-E-Mail über den Konto-Reiter.",
    "fr": "Client créé avec un compte pour {email}. Envoyez l’e-mail de bienvenue via l’onglet du compte.",
}
WAARSCHUWING = {
    "nl": "Klant aangemaakt, maar er bestaat al een gebruiker met dit e-mailadres.",
    "en": "Customer created, but a user with this email address already exists.",
    "de": "Kunde angelegt, aber es gibt bereits einen Benutzer mit dieser E-Mail-Adresse.",
    "fr": "Client créé, mais un utilisateur avec cette adresse e-mail existe déjà.",
}
OPGESLAGEN = {
    "nl": "Klantgegevens opgeslagen",
    "en": "Customer details saved",
    "de": "Kundendaten gespeichert",
    "fr": "Informations du client enregistrées",
}
NIET_OPGESLAGEN = {
    "nl": "Klantgegevens niet opgeslagen: Er bestaat al een andere klant met dit e-mailadres.",
    "en": "Customer details not saved: Another customer with this email address already exists.",
    "de": "Kundendaten nicht gespeichert: Es gibt bereits einen anderen Kunden mit dieser E-Mail-Adresse.",
    "fr": "Informations du client non enregistrées : Un autre client avec cette adresse e-mail existe déjà.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantAanmakenTests(KlantTaalTestCase):
    def test_formulier_per_taal(self) -> None:
        url = reverse("customers:create")
        for taal in PAGINA:
            html = self.pagina(taal, url)
            for tekst in PAGINA[taal]:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            for vraag in VRAAG[taal]:
                with self.subTest(taal=taal, vraag=vraag):
                    self.assertIn(f"'{escapejs(vraag)}'", html)
            if taal != "nl":
                for tekst in set(PAGINA["nl"]) - set(PAGINA[taal]):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
                with self.subTest(taal=taal, nl=VRAAG["nl"][1]):
                    self.assertNotIn(VRAAG["nl"][1], html)

    def test_dubbele_klant_en_account_zonder_mail_per_taal(self) -> None:
        self.maak_klant()
        url = reverse("customers:create")
        for taal in DUBBEL:
            client = self.client_voor(taal)
            dubbel = client.post(url, {"name": "Bram Proef", "email": "anna.proef@example.com"})
            zonder = client.post(url, {"name": "Bram Proef", "create_account": "on"})
            with self.subTest(taal=taal):
                self.assertContains(dubbel, DUBBEL[taal])
                self.assertContains(zonder, ACCOUNT_ZONDER_MAIL[taal])

    def _meldingen(self, client: Client) -> str:
        antwoord = client.get(reverse("customers:list"))
        return " ".join(str(m) for m in antwoord.context["messages"])

    def test_melding_na_aanmaken_met_account_per_taal(self) -> None:
        for index, taal in enumerate(AANGEMAAKT):
            client = self.client_voor(taal)
            email = f"nieuw-{taal}@example.com"
            antwoord = client.post(
                reverse("customers:create"),
                {"name": f"Nieuw {index}", "email": email, "create_account": "on"},
            )
            self.assertEqual(antwoord.status_code, 302)
            with self.subTest(taal=taal):
                self.assertIn(AANGEMAAKT[taal].format(email=email), self._meldingen(client))

    def test_waarschuwing_bij_bestaande_gebruiker_per_taal(self) -> None:
        for index, taal in enumerate(WAARSCHUWING):
            client = self.client_voor(taal)
            email = f"bestaat-{taal}@example.com"
            User.objects.create_user(username=email, email=email)
            client.post(
                reverse("customers:create"),
                {"name": f"Bestaat {index}", "email": email, "create_account": "on"},
            )
            with self.subTest(taal=taal):
                self.assertIn(WAARSCHUWING[taal], self._meldingen(client))

    def test_meldingen_van_opslaan_per_taal(self) -> None:
        klant = self.maak_klant()
        self.maak_klant(name="Bram Proef", email="bram.proef@example.com")
        url = reverse("customers:customer_edit", args=[klant.pk])
        for taal in OPGESLAGEN:
            client = self.client_voor(taal)
            # Lege naam erbij: een dubbel adres als enige fout gaat zonder melding
            # naar het samenvoegscherm (docs/features/klanten-samenvoegen.md).
            client.post(url, {"name": "", "email": "bram.proef@example.com"})
            mislukt = self._meldingen(client)
            kop, zin = NIET_OPGESLAGEN[taal].split(":", 1)
            client.post(url, {"name": "Anna Proef", "email": "anna.proef@example.com"})
            gelukt = self._meldingen(client)
            with self.subTest(taal=taal):
                self.assertIn(kop, mislukt)
                self.assertIn(zin.strip(), mislukt)
                self.assertIn(OPGESLAGEN[taal], gelukt)
