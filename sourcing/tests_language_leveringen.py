"""Leveringen controleren (wachtrij), massabalans en trace in vier talen (BO16)."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escapejs

from core.models import TenantStaff
from core.test_base import AgendaEnBioAanMixin
from orders.tests_language_hulp import TALEN, BestellingTaalTestCase
from recipes.models import Ingredient
from sourcing.models import (
    Levering,
    Leveringsregel,
    LeveringStatus,
    MassabalansArchief,
    Supplier,
)
from sourcing.services.massabalans import DriftStatus, MassabalansRegel

WACHTRIJ = reverse("sourcing:pakbon_wachtrij_page")
MASSABALANS = reverse("sourcing:massabalans_page")

# Zichtbare tekst in het HTML-document zelf.
WACHTRIJ_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        '<h1 class="page-title">Leveringen controleren</h1>',
        ">Alle leveringen<",
        'alt="Voorbeeld van de pakbon"',
        "Wachtrij laden...",
        "Geen leveringen om te controleren - alles is bevestigd.",
        "Controleer elke regel en bevestig. Klopt iets niet? Eén keer Wijzig.",
        'aria-label="Wordt gelezen"',
        "Het lezen duurt langer dan verwacht.",
        "<th>Geleverd</th>",
        ">Ingredient<",
        "Geen ingredient gevonden.",
        "+ Nieuw ingredient maken",
        "? 'bio' : 'bio?'",
        "' : 'Zoek ingredient...'",
        ">Nog koppelen<",
        ">Voorstel:<",
        'aria-label="Naam nieuw ingredient"',
        'placeholder="bv. 60"',
        ">Maak en koppel<",
        "Klopt wat er op de bon staat?",
        'aria-label="Eenheid op pakbon"',
        'title="Stuks per doos of colli (de 6 in 6x1 ltr)"',
        'aria-label="Inhoud per stuk"',
        '<option value="">stuks</option>',
        "Biologisch ",
        ">telt direct mee<",
        'aria-label="Prijssoort"',
        ">regeltotaal<",
        ">excl. btw<",
        "> Verwijderen </button>",
        "Nog niet alles gekoppeld - je kunt toch bevestigen.",
        "Klopt - bevestig levering",
    ),
    "en": (
        '<h1 class="page-title">Check incoming deliveries</h1>',
        ">All incoming deliveries<",
        'alt="Preview of the packing slip"',
        "Loading queue...",
        "No incoming deliveries to check - everything is confirmed.",
        "Check each line and confirm. Something not right? Press Change once.",
        'aria-label="Being read"',
        "Reading is taking longer than expected.",
        "<th>Delivered</th>",
        ">Ingredient<",
        "No ingredient found.",
        "+ Create new ingredient",
        "? 'organic' : 'organic?'",
        "' : 'Search ingredient...'",
        ">Still to link<",
        ">Suggestion:<",
        'aria-label="Name of new ingredient"',
        'placeholder="e.g. 60"',
        ">Create and link<",
        "Is what is on the slip correct?",
        'aria-label="Unit on packing slip"',
        'title="Pieces per box or case (the 6 in 6x1 ltr)"',
        'aria-label="Content per piece"',
        '<option value="">pieces</option>',
        "Organic ",
        ">counts directly<",
        'aria-label="Price type"',
        ">line total<",
        ">excl. VAT<",
        "> Delete </button>",
        "Not everything is linked yet - you can still confirm.",
        "Correct - confirm delivery",
    ),
    "de": (
        '<h1 class="page-title">Wareneingang prüfen</h1>',
        ">Gesamter Wareneingang<",
        'alt="Vorschau des Lieferscheins"',
        "Warteschlange wird geladen...",
        "Kein Wareneingang zu prüfen - alles ist bestätigt.",
        "Prüfe jede Zeile und bestätige. Stimmt etwas nicht? Einmal auf Ändern tippen.",
        'aria-label="Wird gelesen"',
        "Das Lesen dauert länger als erwartet.",
        "<th>Geliefert</th>",
        ">Zutat<",
        "Keine Zutat gefunden.",
        "+ Neue Zutat anlegen",
        "? 'Bio' : 'Bio?'",
        "' : 'Zutat suchen...'",
        ">Noch zuordnen<",
        ">Vorschlag:<",
        'aria-label="Name der neuen Zutat"',
        'placeholder="z. B. 60"',
        ">Anlegen und zuordnen<",
        "Stimmt, was auf dem Lieferschein steht?",
        'aria-label="Einheit auf dem Lieferschein"',
        'title="Stück pro Karton oder Colli (die 6 in 6x1 ltr)"',
        'aria-label="Inhalt pro Stück"',
        '<option value="">Stück</option>',
        "Bio ",
        ">zählt direkt mit<",
        'aria-label="Preisart"',
        ">Zeilensumme<",
        ">exkl. MwSt.<",
        "> Löschen </button>",
        "Noch nicht alles zugeordnet - du kannst trotzdem bestätigen.",
        "Stimmt - Lieferung bestätigen",
    ),
    "fr": (
        '<h1 class="page-title">Contrôler les réceptions</h1>',
        ">Toutes les réceptions<",
        'alt="Aperçu du bon de livraison"',
        "Chargement de la file d’attente...",
        "Aucune réception à contrôler - tout est confirmé.",
        "Vérifiez chaque ligne et confirmez. Quelque chose ne va pas ? Un seul clic sur Modifier.",
        'aria-label="Lecture en cours"',
        "La lecture prend plus de temps que prévu.",
        "<th>Livré</th>",
        ">Ingrédient<",
        "Aucun ingrédient trouvé.",
        "+ Créer un nouvel ingrédient",
        "? 'bio' : 'bio ?'",
        "' : 'Rechercher un ingrédient...'",
        ">À associer<",
        ">Suggestion :<",
        'aria-label="Nom du nouvel ingrédient"',
        'placeholder="p. ex. 60"',
        ">Créer et associer<",
        "Ce qui figure sur le bon est-il correct ?",
        'aria-label="Unité sur le bon de livraison"',
        'title="Pièces par carton ou colis (le 6 dans 6x1 ltr)"',
        'aria-label="Contenu par pièce"',
        '<option value="">pièces</option>',
        "Biologique ",
        ">compte directement<",
        'aria-label="Type de prix"',
        ">total de la ligne<",
        ">HT<",
        "> Supprimer </button>",
        "Tout n’est pas encore associé - vous pouvez quand même confirmer.",
        "Correct - confirmer la réception",
    ),
}
# Teksten in Alpine-expressies (door escapejs gehaald).
WACHTRIJ_ALPINE: dict[str, tuple[str, ...]] = {
    "nl": (
        "Andere pakbon kiezen",
        "Pakbon fotograferen of kiezen",
        "Onbekende leverancier",
        "Gekoppeld aan %(naam)s",
        "Voorstel: %(naam)s overnemen",
    ),
    "en": (
        "Choose a different packing slip",
        "Photograph or choose a packing slip",
        "Unknown supplier",
        "Linked to %(naam)s",
        "Accept suggestion: %(naam)s",
    ),
    "de": (
        "Anderen Lieferschein wählen",
        "Lieferschein fotografieren oder auswählen",
        "Unbekannter Lieferant",
        "Zugeordnet zu %(naam)s",
        "Vorschlag übernehmen: %(naam)s",
    ),
    "fr": (
        "Choisir un autre bon de livraison",
        "Photographier ou choisir un bon de livraison",
        "Fournisseur inconnu",
        "Associé à %(naam)s",
        "Accepter la suggestion : %(naam)s",
    ),
}
WACHTRIJ_TE_KOPPELEN = {
    "nl": "%(aantal)s te koppelen",
    "en": "%(aantal)s to link",
    "de": "%(aantal)s zuzuordnen",
    "fr": "%(aantal)s à associer",
}


class WachtrijTaalTests(BestellingTaalTestCase):
    def test_wachtrij_in_vier_talen(self) -> None:
        paginas = {taal: self.pagina(taal, WACHTRIJ, rol=TenantStaff.ROLE_BAKER) for taal in TALEN}
        for taal in TALEN:
            html = paginas[taal]
            for tekst in WACHTRIJ_TEKST[taal]:
                self.assertIn(tekst, html, f"{taal}: {tekst}")
            for tekst in WACHTRIJ_ALPINE[taal] + (WACHTRIJ_TE_KOPPELEN[taal],):
                self.assertIn(escapejs(tekst), html, f"{taal}: {tekst}")
            if taal != "nl":
                for tekst in WACHTRIJ_TEKST["nl"]:
                    if tekst in WACHTRIJ_TEKST[taal]:
                        continue
                    self.assertNotIn(tekst, html, f"{taal} toont nog NL: {tekst}")


# Foutmeldingen van de wachtrij-API (de JavaScript toont ze letterlijk).
MELDING_REGEL_NIET_GEVONDEN = {
    "nl": "Regel niet gevonden.",
    "en": "Line not found.",
    "de": "Zeile nicht gefunden.",
    "fr": "Ligne introuvable.",
}
MELDING_LEVERING_NIET_GEVONDEN = {
    "nl": "Levering niet gevonden.",
    "en": "Delivery not found.",
    "de": "Wareneingang nicht gefunden.",
    "fr": "Réception introuvable.",
}
MELDING_ONBEKEND_INGREDIENT = {
    "nl": "Onbekend ingredient.",
    "en": "Unknown ingredient.",
    "de": "Unbekannte Zutat.",
    "fr": "Ingrédient inconnu.",
}
MELDING_BESTAAT_AL = {
    "nl": "'Roomboter' bestaat al - koppel dit bestaande ingredient.",
    "en": "'Roomboter' already exists - link this existing ingredient.",
    "de": "„Roomboter“ gibt es bereits - ordne diese bestehende Zutat zu.",
    "fr": "« Roomboter » existe déjà - associez cet ingrédient existant.",
}
MELDING_CONCEPT = {
    "nl": "Alleen concept-leveringen kunnen worden aangepast.",
    "en": "Only draft deliveries can be changed.",
    "de": "Nur Wareneingänge im Entwurf können angepasst werden.",
    "fr": "Seules les réceptions en brouillon peuvent être modifiées.",
}
MELDING_UPLOAD = {
    "nl": "Gebruik een foto (jpg/png) of een PDF van de pakbon.",
    "en": "Use a photo (jpg/png) or a PDF of the packing slip.",
    "de": "Verwende ein Foto (jpg/png) oder ein PDF des Lieferscheins.",
    "fr": "Utilisez une photo (jpg/png) ou un PDF du bon de livraison.",
}
MELDING_INHOUD = {
    "nl": "Vul een inhoud per stuk in bij een gewichtseenheid.",
    "en": "Enter a content per piece for a weight unit.",
    "de": "Gib bei einer Gewichtseinheit einen Inhalt pro Stück an.",
    "fr": "Indiquez un contenu par pièce pour une unité de poids.",
}


class WachtrijMeldingenTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        supplier = Supplier.objects.create(tenant=self.tenant, name="Molen")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=supplier)
        self.regel = Leveringsregel.objects.create(
            levering=self.levering, ruwe_naam="Pot", hoeveelheid=Decimal("1"), eenheid="kg"
        )
        Ingredient.objects.create(tenant=self.tenant, name="Roomboter")

    def _post(self, taal: str, naam: str, args: list[int], data: object = None) -> tuple[int, str]:
        response = self.client_voor(taal, TenantStaff.ROLE_BAKER).post(
            reverse(naam, args=args), data=json.dumps(data or {}), content_type="application/json"
        )
        return response.status_code, response.json()["error"]

    def test_meldingen_in_vier_talen(self) -> None:
        regel = [self.levering.pk, self.regel.pk]
        for taal in TALEN:
            with self.subTest(taal=taal):
                self.assertEqual(
                    self._post(taal, "sourcing:pakbon_regel_koppel", [self.levering.pk, 0]),
                    (404, MELDING_REGEL_NIET_GEVONDEN[taal]),
                )
                self.assertEqual(
                    self._post(taal, "sourcing:pakbon_bevestig", [0]),
                    (404, MELDING_LEVERING_NIET_GEVONDEN[taal]),
                )
                self.assertEqual(
                    self._post(
                        taal, "sourcing:pakbon_regel_koppel", regel, {"ingredient_id": 987654}
                    ),
                    (400, MELDING_ONBEKEND_INGREDIENT[taal]),
                )
                status, melding = self._post(
                    taal, "sourcing:pakbon_regel_nieuw_ingredient", regel, {"naam": "roomboter"}
                )
                self.assertEqual(status, 400)
                self.assertEqual(melding, MELDING_BESTAAT_AL[taal])
                status, melding = self._post(
                    taal,
                    "sourcing:pakbon_regel_inhoud",
                    regel,
                    {"inhoud_eenheid": "kg"},
                )
                self.assertEqual((status, melding), (400, MELDING_INHOUD[taal]))

    def test_concept_en_upload(self) -> None:
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save()
        for taal in TALEN:
            with self.subTest(taal=taal):
                self.assertEqual(
                    self._post(
                        taal,
                        "sourcing:pakbon_regel_verwijder",
                        [self.levering.pk, self.regel.pk],
                    ),
                    (400, MELDING_CONCEPT[taal]),
                )
                response = self.client_voor(taal, TenantStaff.ROLE_BAKER).post(
                    reverse("sourcing:pakbon_upload"),
                    {"foto": SimpleUploadedFile("pakbon.txt", b"geen foto")},
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], MELDING_UPLOAD[taal])


MASSABALANS_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        '<h1 class="page-title">Massabalans</h1>',
        "Biologisch ingekocht vs. verbruikt - per ingredient over een periode.",
        "Basis voor je SKAL-administratie. Bewaar dit overzicht per periode",
        "Bio-certificaten van je leveranciers en je bakkerij",
        "Eigen periode",
        "Exporteer (PDF / CSV)",
        "PDF-document",
        "Ongeldige periode - de huidige maand wordt getoond.",
        ">In orde<",
        "ingredienten binnen marge",
        'mb-stat-label">Controleer</div>',
        "meer bio dan ingekocht",
        ">Geteld deze periode<",
        "ingredienten geteld",
        "Hoe werkt dit?",
        "<strong>Verbruikt</strong> = recept x wat je bakte",
        "(marge 5%)",
        "Binnen marge (acceptabele drift)",
        "Let op (drift groter dan marge, maar verklaarbaar)",
        "Controleer (meer verbruikt dan ingekocht)",
        "<h2>Voorraad tellen</h2>",
        ">Geteld op<",
        "Fysieke teldatum voor alle ingevulde regels.",
        "lokaal bewaard tot opslaan",
        "Klik nogmaals op opslaan als dit bewust is.",
        ">Toch opslaan<",
        "Ingredienten - massabalans",
        ">Telstaat<",
        ">Verwacht over<",
    ),
    "en": (
        '<h1 class="page-title">Mass balance</h1>',
        "Organic purchased vs. used - per ingredient over a period.",
        "Basis for your SKAL records. Keep this overview for each period",
        "Organic certificates of your suppliers and your bakery",
        "Custom period",
        "Export (PDF / CSV)",
        "PDF document",
        "Invalid period - the current month is shown.",
        ">In order<",
        "ingredients within margin",
        'mb-stat-label">Check</div>',
        "more organic than purchased",
        ">Counted this period<",
        "ingredients counted",
        "How does this work?",
        "<strong>Used</strong> = recipe x what you baked",
        "(margin 5%)",
        "Within margin (acceptable difference)",
        "Attention (difference larger than margin, but explainable)",
        "Check (more used than purchased)",
        "<h2>Count stock</h2>",
        ">Counted on<",
        "Physical count date for all filled-in lines.",
        "saved locally until you save",
        "Click save again if this is intentional.",
        ">Save anyway<",
        "Ingredients - mass balance",
        ">Count sheet<",
        ">Expected remaining<",
    ),
    "de": (
        '<h1 class="page-title">Mengenbilanz</h1>',
        "Bio eingekauft vs. verbraucht - pro Zutat über einen Zeitraum.",
        "Grundlage für deine SKAL-Dokumentation. Bewahre diese Übersicht pro Zeitraum",
        "Bio-Zertifikate deiner Lieferanten und deiner Bäckerei",
        "Eigener Zeitraum",
        "Exportieren (PDF / CSV)",
        "PDF-Dokument",
        "Ungültiger Zeitraum - der aktuelle Monat wird angezeigt.",
        ">In Ordnung<",
        "Zutaten innerhalb der Marge",
        'mb-stat-label">Prüfen</div>',
        "mehr Bio als eingekauft",
        ">In diesem Zeitraum gezählt<",
        "Zutaten gezählt",
        "Wie funktioniert das?",
        "<strong>Verbraucht</strong> = Rezept x das, was du gebacken hast",
        "(Marge 5%)",
        "Innerhalb der Marge (akzeptable Differenz)",
        "Achtung (Differenz größer als die Marge, aber erklärbar)",
        "Prüfen (mehr verbraucht als eingekauft)",
        "<h2>Bestand zählen</h2>",
        ">Gezählt am<",
        "Physisches Zähldatum für alle ausgefüllten Zeilen.",
        "lokal gespeichert bis zum Speichern",
        "Klicke noch einmal auf Speichern, wenn das Absicht ist.",
        ">Trotzdem speichern<",
        "Zutaten - Mengenbilanz",
        ">Zählliste<",
        ">Erwarteter Rest<",
    ),
    "fr": (
        '<h1 class="page-title">Bilan matière</h1>',
        "Bio acheté vs. consommé - par ingrédient sur une période.",
        "Base de votre dossier SKAL. Conservez cet aperçu par période",
        "Certificats bio de vos fournisseurs et de votre boulangerie",
        "Période personnalisée",
        "Exporter (PDF / CSV)",
        "Document PDF",
        "Période invalide - le mois en cours est affiché.",
        ">En ordre<",
        "ingrédients dans la marge",
        'mb-stat-label">À vérifier</div>',
        "plus de bio que d’achats",
        ">Compté cette période<",
        "ingrédients comptés",
        "Comment cela fonctionne-t-il ?",
        "<strong>Consommé</strong> = recette x ce que vous avez cuit",
        "(marge 5%)",
        "Dans la marge (écart acceptable)",
        "Attention (écart supérieur à la marge, mais explicable)",
        "À vérifier (plus consommé qu’acheté)",
        "<h2>Compter le stock</h2>",
        ">Compté le<",
        "Date du comptage physique pour toutes les lignes renseignées.",
        "enregistré localement jusqu’à l’enregistrement",
        "Cliquez de nouveau sur Enregistrer si c’est voulu.",
        ">Enregistrer quand même<",
        "Ingrédients - bilan matière",
        ">Feuille de comptage<",
        ">Reste attendu<",
    ),
}

MASSABALANS_DEEL2: dict[str, tuple[str, ...]] = {
    "nl": (
        'mb-bio-tag">bio<',
        "niet meetbaar",
        "niet geteld",
        "Geteld gewicht voor Roggemeel",
        "Roggemeel: controleer je inkoop of recept",
        "Volgens de berekening is er sinds de laatste telling meer biologisch Roggemeel verwerkt (2,0 kg) dan er was (de telling plus 1,0 kg ingekocht).",
        "Los dit op voor je deze periode afsluit.",
        ">draft<",
        "3 ingredienten",
        "Bevroren momentopnames voor je SKAL-administratie.",
        "Archiveer deze periode nu",
        "gemaakt op 31 mei 2026, 10:00",
        "geen PDF",
        "Toelichting kolommen:",
        "Drift = geteld - wat de vorige telling liet verwachten.",
        ">Dit kwartaal</option>",
        ">Aangepaste periode</option>",
        'mb-badge mb-badge-rood">Controleer</span>',
        'mb-badge mb-badge-muted">Niet meetbaar</span>',
        "Sinds de telling meer bio verbruikt dan er was - check je inkoop of recept.",
    ),
    "en": (
        'mb-bio-tag">organic<',
        "not measurable",
        "not counted",
        "Counted weight for Roggemeel",
        "Roggemeel: check your purchasing or recipe",
        "According to the calculation, more organic Roggemeel was used since the last count (2.0 kg) than there was (the count plus 1.0 kg purchased).",
        "Fix this before you close this period.",
        ">draft<",
        "3 ingredients",
        "Frozen snapshots for your SKAL records.",
        "Archive this period now",
        "created on 31 May 2026, 10:00",
        "no PDF",
        "Column notes:",
        "Difference = counted - what the previous count led you to expect.",
        ">This quarter</option>",
        ">Custom period</option>",
        'mb-badge mb-badge-rood">Check</span>',
        'mb-badge mb-badge-muted">Not measurable</span>',
        "More organic used since the count than there was - check your purchasing or recipe.",
    ),
    "de": (
        'mb-bio-tag">Bio<',
        "nicht messbar",
        "nicht gezählt",
        "Gezähltes Gewicht für Roggemeel",
        "Roggemeel: Prüfe deinen Einkauf oder dein Rezept",
        "Laut Berechnung wurde seit der letzten Zählung mehr Bio-Roggemeel verarbeitet (2,0 kg), als vorhanden war (die Zählung plus 1,0 kg eingekauft).",
        "Kläre das, bevor du diesen Zeitraum abschließt.",
        ">Entwurf<",
        "3 Zutaten",
        "Eingefrorene Momentaufnahmen für deine SKAL-Dokumentation.",
        "Diesen Zeitraum jetzt archivieren",
        "erstellt am 31 Mai 2026, 10:00",
        "kein PDF",
        "Erläuterung der Spalten:",
        "Differenz = gezählt - was die vorige Zählung erwarten ließ.",
        ">Dieses Quartal</option>",
        ">Eigener Zeitraum</option>",
        'mb-badge mb-badge-rood">Prüfen</span>',
        'mb-badge mb-badge-muted">Nicht messbar</span>',
        "Seit der Zählung mehr Bio verbraucht, als vorhanden war - prüfe deinen Einkauf oder dein Rezept.",
    ),
    "fr": (
        'mb-bio-tag">bio<',
        "non mesurable",
        "non compté",
        "Poids compté pour Roggemeel",
        "Roggemeel : vérifiez vos achats ou votre recette",
        "D’après le calcul, depuis le dernier inventaire, plus de Roggemeel bio a été utilisé (2,0 kg) qu’il n’y en avait (l’inventaire plus 1,0 kg acheté).",
        "Réglez cela avant de clôturer cette période.",
        ">brouillon<",
        "3 ingrédients",
        "Instantanés figés pour votre dossier SKAL.",
        "Archiver cette période maintenant",
        "créé le 31 mai 2026, 10:00",
        "pas de PDF",
        "Légende des colonnes :",
        "Écart = compté - ce que l’inventaire précédent laissait attendre.",
        ">Ce trimestre</option>",
        ">Période personnalisée</option>",
        'mb-badge mb-badge-rood">À vérifier</span>',
        'mb-badge mb-badge-muted">Non mesurable</span>',
        "Plus de bio consommé depuis l’inventaire qu’il n’y en avait - vérifiez vos achats ou votre recette.",
    ),
}
MASSABALANS_LEEG: dict[str, tuple[str, ...]] = {
    "nl": (
        "Nog geen biologische ingredienten of leveringen in deze periode.",
        "Nog geen archieven. Archiveer een periode of wacht op de maandelijkse automatische archivering.",
    ),
    "en": (
        "No organic ingredients or incoming deliveries in this period yet.",
        "No archives yet. Archive a period or wait for the monthly automatic archiving.",
    ),
    "de": (
        "In diesem Zeitraum gibt es noch keine Bio-Zutaten oder Wareneingänge.",
        "Noch keine Archive. Archiviere einen Zeitraum oder warte auf die monatliche automatische Archivierung.",
    ),
    "fr": (
        "Aucun ingrédient bio ni aucune réception sur cette période pour l’instant.",
        "Aucune archive pour l’instant. Archivez une période ou attendez l’archivage automatique mensuel.",
    ),
}


def _balansregels() -> list[MassabalansRegel]:
    """Een rode vlag en een regel binnen de marge: genoeg om telstaat en kaart te tonen."""
    return [
        MassabalansRegel(
            ingredient_id=1,
            naam="Roggemeel",
            ingekocht_g=Decimal("1000"),
            verbruikt_g=Decimal("2000"),
            verwacht_g=Decimal("-1000"),
            geteld_g=None,
            drift_g=None,
            meetbaar=True,
            drift_status=DriftStatus.RODE_VLAG,
        ),
        MassabalansRegel(
            ingredient_id=2,
            naam="Spelt",
            ingekocht_g=Decimal("5000"),
            verbruikt_g=Decimal("1000"),
            verwacht_g=Decimal("4000"),
            geteld_g=Decimal("4100"),
            drift_g=Decimal("100"),
            meetbaar=True,
            drift_status=DriftStatus.BINNEN_MARGE,
        ),
        MassabalansRegel(
            ingredient_id=3,
            naam="Eieren",
            ingekocht_g=Decimal("0"),
            verbruikt_g=Decimal("0"),
            verwacht_g=None,
            geteld_g=None,
            drift_g=None,
            meetbaar=False,
            drift_status=DriftStatus.NIET_MEETBAAR,
        ),
    ]


MASSABALANS_PERIODE: dict[str, tuple[str, ...]] = {
    "nl": ("Mei 2026", "1 mei - 31 mei 2026", "Q2 2026 (apr - jun)", "2 april - 30 juni 2026"),
    "en": ("May 2026", "1 May - 31 May 2026", "Q2 2026 (Apr - Jun)", "2 April - 30 June 2026"),
    "de": ("Mai 2026", "1 Mai - 31 Mai 2026", "Q2 2026 (Apr - Jun)", "2 April - 30 Juni 2026"),
    "fr": ("Mai 2026", "1 mai - 31 mai 2026", "Q2 2026 (avr - jui)", "2 avril - 30 juin 2026"),
}
MELDING_ARCHIEF_LEEG = {
    "nl": "Geen biologische activiteit in deze periode - niets om te archiveren.",
    "en": "No organic activity in this period - nothing to archive.",
    "de": "Keine Bio-Aktivität in diesem Zeitraum - nichts zu archivieren.",
    "fr": "Aucune activité bio sur cette période - rien à archiver.",
}
MELDING_TELDATUM = {
    "nl": "De teldatum kan niet in de toekomst liggen.",
    "en": "The count date cannot be in the future.",
    "de": "Das Zähldatum darf nicht in der Zukunft liegen.",
    "fr": "La date de comptage ne peut pas être dans le futur.",
}
MELDING_GEWICHTSEENHEID = {
    "nl": "Tel de voorraad in een gewichtseenheid (kg of g).",
    "en": "Count the stock in a weight unit (kg or g).",
    "de": "Zähle den Bestand in einer Gewichtseinheit (kg oder g).",
    "fr": "Comptez le stock dans une unité de poids (kg ou g).",
}


class MassabalansTaalTests(AgendaEnBioAanMixin, BestellingTaalTestCase):
    def _controleer(self, taal: str, html: str, tekst: dict[str, tuple[str, ...]]) -> None:
        for gevraagd in tekst[taal]:
            self.assertIn(gevraagd, html, f"{taal}: {gevraagd}")
        if taal != "nl":
            for nl in tekst["nl"]:
                if nl not in tekst[taal]:
                    self.assertNotIn(nl, html, f"{taal} toont nog NL: {nl}")

    def test_massabalans_in_vier_talen(self) -> None:
        MassabalansArchief.objects.create(
            tenant=self.tenant,
            periode_start=datetime(2026, 5, 1).date(),
            periode_end=datetime(2026, 5, 31).date(),
            periode_label="Mei 2026",
            gegenereerd_at=timezone.make_aware(datetime(2026, 5, 31, 10, 0)),
        )
        for taal in TALEN:
            with (
                self.subTest(taal=taal),
                patch(
                    "sourcing.views_massabalans.compute_massabalans", return_value=_balansregels()
                ),
            ):
                html = self.pagina(taal, MASSABALANS + "?van=kapot", rol=TenantStaff.ROLE_BAKER)
                self._controleer(taal, html, MASSABALANS_TEKST)
                self._controleer(taal, html, MASSABALANS_DEEL2)

    def test_lege_stand_in_vier_talen(self) -> None:
        for taal in TALEN:
            with (
                self.subTest(taal=taal),
                patch("sourcing.views_massabalans.compute_massabalans", return_value=[]),
            ):
                html = self.pagina(taal, MASSABALANS, rol=TenantStaff.ROLE_BAKER)
                self._controleer(taal, html, MASSABALANS_LEEG)

    def test_periodelabels_volgen_de_taal(self) -> None:
        for taal in TALEN:
            with (
                self.subTest(taal=taal),
                patch("sourcing.views_massabalans.compute_massabalans", return_value=[]),
            ):
                maand = self.pagina(
                    taal, MASSABALANS + "?van=2026-05-01&tot=2026-05-31", rol=TenantStaff.ROLE_BAKER
                )
                kwartaal = self.pagina(
                    taal, MASSABALANS + "?van=2026-04-01&tot=2026-06-30", rol=TenantStaff.ROLE_BAKER
                )
                eigen = self.pagina(
                    taal, MASSABALANS + "?van=2026-04-02&tot=2026-06-30", rol=TenantStaff.ROLE_BAKER
                )
                gevraagd = MASSABALANS_PERIODE[taal]
                self.assertIn(f">{gevraagd[0]}<", maand)
                self.assertIn(gevraagd[1], maand)
                self.assertIn(gevraagd[2], kwartaal)
                self.assertIn(gevraagd[3], eigen)

    def test_api_meldingen_in_vier_talen(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal, TenantStaff.ROLE_BAKER)
            with self.subTest(taal=taal):
                archief = client.post(
                    reverse("sourcing:massabalans_archiveer"),
                    data=json.dumps({"periode_start": "2026-05-01", "periode_end": "2026-05-31"}),
                    content_type="application/json",
                )
                self.assertEqual(archief.status_code, 400)
                self.assertEqual(archief.json()["error"], MELDING_ARCHIEF_LEEG[taal])
                toekomst = client.post(
                    reverse("sourcing:voorraad_tellingen_bulk_invoeren"),
                    data=json.dumps(
                        {
                            "teldatum": "2999-01-01",
                            "regels": [{"ingredient_id": 1, "hoeveelheid": "1", "eenheid": "kg"}],
                        }
                    ),
                    content_type="application/json",
                )
                self.assertEqual(toekomst.status_code, 400)
                self.assertEqual(toekomst.json()["error"], MELDING_TELDATUM[taal])
                eenheid = client.post(
                    reverse("sourcing:voorraad_telling_invoeren"),
                    data=json.dumps({"ingredient_id": 1, "hoeveelheid": "1", "eenheid": "stuks"}),
                    content_type="application/json",
                )
                self.assertEqual(eenheid.status_code, 400)
                self.assertEqual(eenheid.json()["error"], MELDING_GEWICHTSEENHEID[taal])
