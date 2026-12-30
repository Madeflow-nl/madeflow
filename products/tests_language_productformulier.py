"""Het productformulier (nieuw en bewerken) in de backoffice in vier talen (BO05T019 en verder).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Productnamen en andere eigen inhoud blijven zoals ingevoerd.
"""

from __future__ import annotations

from collections.abc import Mapping

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

# Per taal: titel, foutsamenvatting, knoppen, dupliceerdialoog, receptkaart en allergenenkaart.
TEKSTEN = {
    "nl": (
        "Nieuw product",
        "Controleer deze velden:",
        "Product dupliceren",
        "Prijzen overnemen",
        "Opnieuw synchroniseren",
        "Koppel een recept om ingrediënten en allergenen over te nemen.",
        "Ingrediënten & Allergenen",
        "Allergenen (EU 1169/2011)",
        "Ingrediënten bevatten mogelijk: %(allergenen)s. Controleer de allergenen.",
    ),
    "en": (
        "New product",
        "Please check these fields:",
        "Duplicate product",
        "Copy prices",
        "Synchronise again",
        "Link a recipe to copy its ingredients and allergens.",
        "Ingredients & allergens",
        "Allergens (EU 1169/2011)",
        "Ingredients may contain: %(allergenen)s. Please check the allergens.",
    ),
    "de": (
        "Neues Produkt",
        "Bitte überprüfe diese Felder:",
        "Produkt duplizieren",
        "Preise übernehmen",
        "Erneut synchronisieren",
        "Verknüpfe ein Rezept, um Zutaten und Allergene zu übernehmen.",
        "Zutaten & Allergene",
        "Allergene (EU 1169/2011)",
        "Die Zutaten enthalten möglicherweise: %(allergenen)s. Bitte prüfe die Allergene.",
    ),
    "fr": (
        "Nouveau produit",
        "Veuillez vérifier ces champs :",
        "Dupliquer le produit",
        "Reprendre les prix",
        "Synchroniser à nouveau",
        "Liez une recette pour reprendre ses ingrédients et allergènes.",
        "Ingrédients et allergènes",
        "Allergènes (UE 1169/2011)",
        "Les ingrédients contiennent peut-être : %(allergenen)s. Veuillez vérifier les allergènes.",
    ),
}
NEDERLANDS = (
    "Controleer deze velden",
    "Product dupliceren",
    "Prijzen overnemen",
    "Opnieuw synchroniseren",
    "Controleer de allergenen",
)


# Synchronisatiedialoog en prijsblok.
DIALOOG = {
    "nl": (
        "Gegevens overnemen uit %(recept)s",
        "Voedingswaarden overnemen",
        "BTW-categorie",
        "Varianten hebben eigen prijzen.",
    ),
    "en": (
        "Copy data from %(recept)s",
        "Copy nutrition information",
        "VAT category",
        "Variants have their own prices.",
    ),
    "de": (
        "Daten aus %(recept)s übernehmen",
        "Nährwerte übernehmen",
        "MwSt.-Kategorie",
        "Varianten haben eigene Preise.",
    ),
    "fr": (
        "Reprendre les données de %(recept)s",
        "Reprendre les valeurs nutritionnelles",
        "Catégorie de TVA",
        "Les variantes ont leurs propres prix.",
    ),
}


# Basisgegevens, eerste helft: labels, plaatshouders en hints.
BASIS = {
    "nl": (
        "Basisgegevens",
        "Productnaam",
        "Naam *",
        "Leeg = korte beschrijving wordt ook hier gebruikt.",
        "Tip van de bakker",
    ),
    "en": (
        "Basic details",
        "Product name",
        "Name *",
        "Empty = the short description is used here as well.",
        "Baker’s tip",
    ),
    "de": (
        "Grunddaten",
        "Produktname",
        "Name *",
        "Leer = die Kurzbeschreibung wird auch hier verwendet.",
        "Tipp vom Bäcker",
    ),
    "fr": (
        "Informations de base",
        "Nom du produit",
        "Nom *",
        "Vide = la description courte est aussi utilisée ici.",
        "Le conseil du boulanger",
    ),
}


# Basisgegevens, tweede helft: herkomst, leverancier, bio en link.
BASIS_ONDER = {
    "nl": (
        "Van welke leverancier?",
        "Waar is het geteeld?",
        "Link naar meer info",
        "Biologisch gecertificeerd",
    ),
    "en": (
        "From which supplier?",
        "Where was it grown?",
        "Link to more information",
        "Certified organic",
    ),
    "de": (
        "Von welchem Lieferanten?",
        "Wo wurde es angebaut?",
        "Link zu weiteren Informationen",
        "Bio-zertifiziert",
    ),
    "fr": (
        "De quel fournisseur ?",
        "Où a-t-il été cultivé ?",
        "Lien vers plus d’informations",
        "Certifié bio",
    ),
}


# Kaart Gewicht & Tags.
GEWICHT = {
    "nl": ("Gewicht (gram)", "Past in brievenbuspakje", "past niet", "Tag + Enter"),
    "en": ("Weight (grams)", "Fits in a letterbox parcel", "does not fit", "Tag + Enter"),
    "de": ("Gewicht (Gramm)", "Passt in ein Briefkastenpäckchen", "passt nicht", "Tag + Enter"),
    "fr": (
        "Poids (grammes)",
        "Tient dans un colis boîte aux lettres",
        "ne tient pas",
        "Tag + Entrée",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ProductformulierTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str) -> str:
        # escapejs schrijft een streepje in Alpine-zinnen als -; terug naar het teken.
        return self.pagina(taal, reverse("products:create")).replace("\\u002D", "-")

    def test_formulier_per_taal(self) -> None:
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_synchronisatiedialoog_en_prijzen_per_taal(self) -> None:
        for taal, teksten in DIALOOG.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in ("Gegevens overnemen", "BTW-categorie", "eigen prijzen"):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_basisgegevens_per_taal(self) -> None:
        for taal, teksten in BASIS.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in ("Productnaam", "Uitgebreide beschrijving", "Verschijnt als ballonnetje"):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_basisgegevens_onderste_helft_per_taal(self) -> None:
        for taal, teksten in BASIS_ONDER.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in (
                    "Van welke leverancier",
                    "Waar is het geteeld",
                    "Geen of eigen product",
                    "Staat als",
                ):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_gewichtkaart_per_taal(self) -> None:
        for taal, teksten in GEWICHT.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in ("Gewicht (gram)", "brievenbuspakje", "per pakje"):
                    self.assertNotIn(nl, html, (taal, nl))


# Kaart Productkennis.
KENNIS = {
    "nl": (
        "Productkennis",
        "Waar gebruik je het voor?",
        "+ Kenmerk toevoegen",
        "Antwoord op vraag",
    ),
    "en": (
        "Product knowledge",
        "What do you use it for?",
        "+ Add feature",
        "Answer to question",
    ),
    "de": ("Produktwissen", "Wofür verwendest du es?", "+ Merkmal hinzufügen", "Antwort auf Frage"),
    "fr": (
        "Connaissances sur le produit",
        "À quoi vous sert-il ?",
        "+ Ajouter une caractéristique",
        "Réponse à la question",
    ),
}


# Kaart Afbeelding en het begin van Beschikbaarheid.
AFBEELDING_EN_BESCHIKBAARHEID = {
    "nl": (
        "Klik of sleep een afbeelding",
        "Tweede foto (hover)",
        "Beschikbaar vanaf",
        "Verberg buiten de beschikbare periode",
    ),
    "en": (
        "Click or drag an image",
        "Second photo (hover)",
        "Available from",
        "Hide outside the availability period",
    ),
    "de": (
        "Klicke oder ziehe ein Bild hierher",
        "Zweites Foto (Hover)",
        "Verfügbar ab",
        "Außerhalb des Verfügbarkeitszeitraums ausblenden",
    ),
    "fr": (
        "Cliquez ou glissez une image",
        "Deuxième photo (survol)",
        "Disponible à partir du",
        "Masquer en dehors de la période de disponibilité",
    ),
}


# Beschikbaarheid, limieten per dag, week en periode.
LIMIETEN = {
    "nl": (
        "Beperk het aantal per dag",
        "Maximaal per week",
        "Eenmalige limiet voor een periode",
        "+ Periode toevoegen",
    ),
    "en": (
        "Limit the quantity per day",
        "Maximum per week",
        "One-off limit for a period",
        "+ Add period",
    ),
    "de": (
        "Anzahl pro Tag begrenzen",
        "Maximal pro Woche",
        "Einmaliges Limit für einen Zeitraum",
        "+ Zeitraum hinzufügen",
    ),
    "fr": (
        "Limiter la quantité par jour",
        "Maximum par semaine",
        "Limite ponctuelle pour une période",
        "+ Ajouter une période",
    ),
}


# Beschikbaarheid, voorraad, uitverkocht en besteltijd.
VOORRAAD_EN_BESTELTIJD = {
    "nl": (
        "Op voorraad",
        "Verberg als uitverkocht",
        "Minimale besteltijd voor dit product",
        "Geen dagelijkse limiet",
    ),
    "en": (
        "In stock",
        "Hide when sold out",
        "Minimum order lead time for this product",
        "No daily limit",
    ),
    "de": (
        "Auf Lager",
        "Ausblenden, wenn ausverkauft",
        "Mindestvorlauf für Bestellungen dieses Produkts",
        "Kein Tageslimit",
    ),
    "fr": (
        "En stock",
        "Masquer si épuisé",
        "Délai de commande minimum pour ce produit",
        "Pas de limite journalière",
    ),
}


# Varianten en de prijseditor per variant.
VARIANTEN = {
    "nl": (
        "+ Variant toevoegen",
        "Variant naam *",
        "Zonder gewicht: geen prijs-per-kilo",
        "Variant actief",
    ),
    "en": (
        "+ Add variant",
        "Variant name *",
        "Without a weight: no price per kilo",
        "Variant active",
    ),
    "de": (
        "+ Variante hinzufügen",
        "Variantenname *",
        "Ohne Gewicht: kein Kilopreis",
        "Variante aktiv",
    ),
    "fr": (
        "+ Ajouter une variante",
        "Nom de la variante *",
        "Sans poids : pas de prix au kilo",
        "Variante active",
    ),
}


# Opties en het eerste deel van de kaart Instellingen.
OPTIES_EN_INSTELLINGEN = {
    "nl": (
        "+ Optie toevoegen",
        "Meerprijs per prijscategorie",
        "Retourneerbaar",
        "Uitsluiten van productie",
    ),
    "en": (
        "+ Add option",
        "Surcharge per price category",
        "Returnable",
        "Exclude from production",
    ),
    "de": (
        "+ Option hinzufügen",
        "Aufpreis pro Preiskategorie",
        "Retournierbar",
        "Von der Produktion ausschließen",
    ),
    "fr": (
        "+ Ajouter une option",
        "Supplément par catégorie de prix",
        "Retournable",
        "Exclure de la production",
    ),
}


# Kaart Instellingen: digitaal product, nieuw, persoonlijke tekst en geschiedenis.
INSTELLINGEN_2 = {
    "nl": (
        "Digitaal product (pdf)",
        "Tonen als nieuw",
        "Toeslag persoonlijke tekst",
        "Wijzigingsgeschiedenis",
    ),
    "en": (
        "Digital product (PDF)",
        "Show as new",
        "Surcharge for personal text",
        "Change history",
    ),
    "de": (
        "Digitales Produkt (PDF)",
        "Als neu anzeigen",
        "Aufpreis für persönlichen Text",
        "Änderungsverlauf",
    ),
    "fr": (
        "Produit numérique (PDF)",
        "Afficher comme nouveau",
        "Supplément pour texte personnalisé",
        "Historique des modifications",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ProductformulierKaartenTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str) -> str:
        return self.pagina(taal, reverse("products:create")).replace("\\u002D", "-")

    def _controleer(self, teksten: Mapping[str, tuple[str, ...]], weg: tuple[str, ...]) -> None:
        for taal, tekst_taal in teksten.items():
            html = self._html(taal)
            for tekst in tekst_taal:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in weg:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_kennis_per_taal(self) -> None:
        self._controleer(
            KENNIS, ("Waar gebruik je het voor", "Kenmerk toevoegen", "Vragen en antwoorden")
        )

    def test_afbeelding_en_beschikbaarheid_per_taal(self) -> None:
        self._controleer(
            AFBEELDING_EN_BESCHIKBAARHEID,
            (
                "Klik of sleep",
                "Tweede foto",
                "Beschikbaar vanaf",
                "Verberg buiten",
            ),
        )

    def test_limieten_per_taal(self) -> None:
        self._controleer(
            LIMIETEN,
            (
                "Beperk het aantal",
                "Maximaal per week",
                "Maximaal in deze",
                "Periode toevoegen",
            ),
        )

    def test_voorraad_en_besteltijd_per_taal(self) -> None:
        self._controleer(
            VOORRAAD_EN_BESTELTIJD,
            ("Verberg als uitverkocht", "Minimale besteltijd", "Geen dagelijkse limiet"),
        )

    def test_varianten_per_taal(self) -> None:
        self._controleer(
            VARIANTEN,
            (
                "+ Variant toevoegen",
                "Variant naam",
                "Zonder gewicht",
                "Variant actief",
            ),
        )

    def test_opties_en_instellingen_per_taal(self) -> None:
        self._controleer(
            OPTIES_EN_INSTELLINGEN,
            (
                "+ Optie toevoegen",
                "Meerprijs per",
                "Retourneerbaar",
                "Uitsluiten van productie",
            ),
        )

    def test_instellingen_tweede_deel_per_taal(self) -> None:
        self._controleer(
            INSTELLINGEN_2,
            (
                "Digitaal product",
                "Tonen als nieuw",
                "Toeslag persoonlijke",
                "Wijzigingsgeschiedenis",
            ),
        )
