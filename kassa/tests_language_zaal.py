"""Zaal (plattegrond) van de kassa in vier talen (BO02T072 e.v.)."""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils.html import escapejs

from core.models import TenantStaff
from kassa.tests_language_kastelling import HOST, TaalPaginaTests

TALEN = ("nl", "en", "de", "fr")
Rij = tuple[str, str, str, str, str]

# (omlijsting met {} voor de tekst, nl, en, de, fr), zoals de pagina de tekst toont.
KOP_EN_GEREEDSCHAP: list[Rij] = [
    ("{}", "Zaal bewerken", "Edit room", "Gastraum bearbeiten", "Modifier la salle"),
    ("@click=\"wisselStand('bouwen')\">{}</button>", "Bouwen", "Build", "Bauen", "Construire"),
    (
        "@click=\"wisselStand('inrichten')\">{}</button>",
        "Inrichten",
        "Furnish",
        "Einrichten",
        "Aménager",
    ),
    (
        "x-cloak>{}</span>",
        "Tik een bezette tafel aan om de rekening te bewerken.",
        "Tap an occupied table to edit its bill.",
        "Tippe einen belegten Tisch an, um die Rechnung zu bearbeiten.",
        "Touchez une table occupée pour modifier son addition.",
    ),
    ("x-cloak>{}</button>", "Klaar", "Done", "Fertig", "Terminé"),
    (
        "{}",
        "Rekening van %(naam)s (%(bedrag)s) verhuizen: kies de nieuwe tafel.",
        "Move the bill of %(naam)s (%(bedrag)s): pick the new table.",
        "Rechnung von %(naam)s (%(bedrag)s) umsetzen: Wähle den neuen Tisch.",
        "Déplacer l’addition de %(naam)s (%(bedrag)s) : choisissez la nouvelle table.",
    ),
    (
        "<span>{}</span>",
        "Een vrije tafel is meteen verhuisd. Een bezette tafel vraagt eerst of je samenvoegt.",
        "Moving to a free table happens straight away. An occupied table first asks whether you want to merge.",
        "Das Umsetzen auf einen freien Tisch geschieht sofort. Bei einem belegten Tisch wirst du zuerst gefragt, ob du zusammenlegst.",
        "Le déplacement vers une table libre est immédiat. Pour une table occupée, on vous demande d’abord si vous regroupez.",
    ),
    ('x-show="zaalLaden">{}</p>', "Laden...", "Loading...", "Wird geladen...", "Chargement..."),
    ('<span class="k-zaal-palet-kop">{}</span>', "Kiezen", "Select", "Auswahl", "Sélection"),
    ("</svg>{}</button>", "Aanwijzen", "Pointer", "Zeiger", "Pointeur"),
    ('<span class="k-zaal-palet-kop">{}</span>', "Bouwen", "Build", "Bauen", "Construire"),
    ("</svg>{}</button>", "Muur", "Wall", "Wand", "Mur"),
    ("</svg>{}</button>", "Deur", "Door", "Tür", "Porte"),
    ("</svg>{}</button>", "Raam", "Window", "Fenster", "Fenêtre"),
    (
        '<span class="k-zaal-palet-kop">{}</span>',
        "Inrichting",
        "Furnishings",
        "Einrichtung",
        "Aménagement",
    ),
    ("</svg>{}</button>", "Toonbank", "Counter", "Theke", "Comptoir"),
    ("</svg>{}</button>", "Vitrine", "Display case", "Vitrine", "Vitrine"),
    ("</svg>{}</button>", "Plant", "Plant", "Pflanze", "Plante"),
    ('<span class="k-zaal-palet-kop">{}</span>', "Tafels", "Tables", "Tische", "Tables"),
    ("</svg>{}</button>", "Rond, 2", "Round, 2", "Rund, 2", "Rond, 2"),
    ("</svg>{}</button>", "Vierkant, 4", "Square, 4", "Quadratisch, 4", "Carré, 4"),
]

# Soortnaam van een onderdeel in het eigenschappenkaartje (zaalSelectie.kind is een code).
SOORTEN: list[tuple[str, str, str, str, str]] = [
    ("muur", "Muur", "Wall", "Wand", "Mur"),
    ("deur", "Deur", "Door", "Tür", "Porte"),
    ("raam", "Raam", "Window", "Fenster", "Fenêtre"),
    ("zonegrens", "Zonegrens", "Zone boundary", "Zonengrenze", "Limite de zone"),
    ("toonbank", "Toonbank", "Counter", "Theke", "Comptoir"),
    ("vitrine", "Vitrine", "Display case", "Vitrine", "Vitrine"),
    ("plant", "Plant", "Plant", "Pflanze", "Plante"),
    ("zonelabel", "Zonelabel", "Zone label", "Zonenbeschriftung", "Étiquette de zone"),
]

TAFEL_EN_KAARTJE: list[Rij] = [
    ("{}", "%(minuten)s min", "%(minuten)s min", "%(minuten)s Min.", "%(minuten)s min"),
    ("{}", "%(seats)s pers.", "%(seats)s seats", "%(seats)s Pers.", "%(seats)s pers."),
    ("{}", "Tafel bewerken", "Edit table", "Tisch bearbeiten", "Modifier la table"),
    ("{}", "Onderdeel", "Item", "Element", "Élément"),
    ('<label for="zaal-naam">{}</label>', "Naam", "Name", "Name", "Nom"),
    ("<label>{}</label>", "Stoelen", "Seats", "Stühle", "Chaises"),
    ("<label>{}</label>", "Maat", "Size", "Größe", "Taille"),
    (
        "<span>{}</span>",
        "Sleep de hoek van de tafel om hem langer of breder te maken.",
        "Drag the corner of the table to make it longer or wider.",
        "Zieh an der Ecke des Tischs, um ihn länger oder breiter zu machen.",
        "Faites glisser le coin de la table pour l’allonger ou l’élargir.",
    ),
    ("<label>{}</label>", "Vorm", "Shape", "Form", "Forme"),
    ("@click=\"zetVorm('rond')\">{}</button>", "Rond", "Round", "Rund", "Rond"),
    (
        "@click=\"zetVorm('vierkant')\">{}</button>",
        "Vierkant",
        "Square",
        "Quadratisch",
        "Carré",
    ),
    ("{}", "Andere kant op", "Flip direction", "Andere Richtung", "Autre sens"),
    (
        "{}",
        "Kwartslag draaien",
        "Rotate a quarter turn",
        "Vierteldrehung",
        "Rotation d’un quart de tour",
    ),
    ("<label>{}</label>", "Kleur", "Color", "Farbe", "Couleur"),
    ("{}", "Kleur %(kleur)s", "Color %(kleur)s", "Farbe %(kleur)s", "Couleur %(kleur)s"),
    ("{}", "Standaardkleur", "Default color", "Standardfarbe", "Couleur par défaut"),
    ('@click="verwijderSelectie()">{}</button>', "Verwijderen", "Remove", "Entfernen", "Retirer"),
]

VOET_EN_BEVESTIGEN: list[Rij] = [
    ("{}", "%(aantal)s tafels", "%(aantal)s tables", "%(aantal)s Tische", "%(aantal)s tables"),
    (
        "{}",
        "· %(aantal)s onderdelen",
        "· %(aantal)s items",
        "· %(aantal)s Elemente",
        "· %(aantal)s éléments",
    ),
    ('<span class="k-zaal-palet-kop">{}</span>', "Zaal", "Room", "Gastraum", "Salle"),
    ("<span>{}</span>", "bij", "by", "mal", "sur"),
    ('@click="zaalVierkant()">{}</button>', "vierkant", "square", "quadratisch", "carré"),
    (
        "{}",
        "'rond' : 'rechthoek'",
        "'round' : 'rectangle'",
        "'rund' : 'rechteckig'",
        "'rond' : 'rectangle'",
    ),
    (
        "x-cloak>{}</span>",
        "Tik op de vloer om te plaatsen.",
        "Tap the floor to place it.",
        "Tippe auf den Boden, um es zu platzieren.",
        "Touchez le sol pour le placer.",
    ),
    (
        "x-cloak>{}</span>",
        "Tik iets aan om het te wijzigen, of pak een tafel op om te verschuiven.",
        "Tap something to change it, or pick up a table to move it.",
        "Tippe etwas an, um es zu ändern, oder nimm einen Tisch auf, um ihn zu verschieben.",
        "Touchez un élément pour le modifier, ou prenez une table pour la déplacer.",
    ),
    (
        '<p class="k-zaal-hint">{}</p>',
        "Dit is niet terug te draaien.",
        "This cannot be undone.",
        "Das lässt sich nicht rückgängig machen.",
        "Cette action est irréversible.",
    ),
    (
        '@click="bevestigSamenvoegen()">{}</button>',
        "Samenvoegen",
        "Merge",
        "Zusammenlegen",
        "Regrouper",
    ),
    (
        '@click="bevestigTafel()">{}</button>',
        "Zet op de tafel",
        "Put on the table",
        "Auf den Tisch setzen",
        "Mettre sur la table",
    ),
    (
        '<p class="k-zaal-hint">{}</p>',
        "De tafel wordt vrijgegeven zodra de betaling binnen is.",
        "The table is released as soon as the payment has come in.",
        "Der Tisch wird freigegeben, sobald die Zahlung eingegangen ist.",
        "La table est libérée dès que le paiement est reçu.",
    ),
    (
        '@click="afbrekenTafelPin()">{}</button>',
        "Afbreken",
        "Cancel",
        "Abbrechen",
        "Interrompre",
    ),
]


@override_settings(ALLOWED_HOSTS=["*"])
class ZaalLanguageTests(TaalPaginaTests):
    """De zaal staat als template in het verkoopscherm (/); bewerken is eigenaarswerk."""

    def pagina(
        self,
        taal: str,
        pad: str,
        host: str = HOST,
        data: dict[str, str] | None = None,
        status: int = 200,
    ) -> str:
        user = User.objects.create_user(
            username=f"zaal_{taal}_{User.objects.count()}", password="kassa-wachtwoord-1"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            language_preference=taal if taal != "nl" else "",
        )
        client = Client()
        client.force_login(user)
        response = client.get(pad, HTTP_HOST=host)
        self.assertEqual(response.status_code, status)
        return " ".join(response.content.decode().split())

    @staticmethod
    def compact(tekst: str) -> str:
        return re.sub(r"\s*([<>])\s*", r"\1", " ".join(tekst.split()))

    def bevat(self, html: str, tekst: str) -> bool:
        """In Alpine-tekst zet escapejs een koppelteken om naar \\u002D."""
        tekst = self.compact(tekst)
        return tekst in html or tekst.replace("-", "\\u002D") in html

    def controleer_rijen(self, rijen: list[Rij]) -> None:
        for kolom, taal in enumerate(TALEN, start=1):
            html = self.compact(self.pagina(taal, "/"))
            for rij in rijen:
                tekst = rij[0].format(rij[kolom])
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertTrue(self.bevat(html, tekst))
                    if taal != "nl" and rij[kolom] != rij[1]:
                        self.assertFalse(self.bevat(html, rij[0].format(rij[1])))

    def test_kop_en_gereedschap_in_vier_talen(self) -> None:
        self.controleer_rijen(KOP_EN_GEREEDSCHAP)

    def test_soortnaam_in_kaartje_in_vier_talen(self) -> None:
        for kolom, taal in enumerate(TALEN, start=1):
            html = self.pagina(taal, "/")
            for rij in SOORTEN:
                tekst = f"{rij[0]}: '{escapejs(rij[kolom])}'"
                with self.subTest(taal=taal, soort=rij[0]):
                    self.assertIn(tekst, html)

    def test_tafel_en_kaartje_in_vier_talen(self) -> None:
        self.controleer_rijen(TAFEL_EN_KAARTJE)

    def test_voet_en_bevestigen_in_vier_talen(self) -> None:
        self.controleer_rijen(VOET_EN_BEVESTIGEN)
