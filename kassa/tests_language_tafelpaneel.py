"""Tafelpaneel van de kassa in vier talen (BO02T065 e.v.)."""

from __future__ import annotations

import re

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

TALEN = ("nl", "en", "de", "fr")

# (omlijsting met {} voor de tekst, nl, en, de, fr), zoals de pagina de tekst toont.
KOP_EN_WACHTEN: list[tuple[str, str, str, str, str]] = [
    ("{}", "Tafel %(naam)s", "Table %(naam)s", "Tisch %(naam)s", "Table %(naam)s"),
    (
        "{}",
        "%(minuten)s min stil",
        "%(minuten)s min idle",
        "%(minuten)s Min. inaktiv",
        "%(minuten)s min d’inactivité",
    ),
    (
        "{}",
        "al betaald %(bedrag)s",
        "already paid %(bedrag)s",
        "bereits bezahlt %(bedrag)s",
        "déjà payé %(bedrag)s",
    ),
    (
        '@click="cartOpen = false">{}</button>',
        "Bijbestellen",
        "Add items",
        "Nachbestellen",
        "Ajouter des articles",
    ),
    (
        "<span>{}</span> </button>",
        "Sluiten",
        "Close",
        "Schließen",
        "Fermer",
    ),
    (
        "{}",
        "%(naam)s: volg de pinautomaat",
        "%(naam)s: follow the card terminal",
        "%(naam)s: Folge dem Kartenterminal",
        "%(naam)s : suivez le terminal de paiement",
    ),
    (
        "<p>{}</p>",
        "De tafel wordt vrijgegeven zodra de betaling binnen is.",
        "The table is released as soon as the payment has come in.",
        "Der Tisch wird freigegeben, sobald die Zahlung eingegangen ist.",
        "La table est libérée dès que le paiement est reçu.",
    ),
    (
        "<strong>{}</strong>",
        "Deze bestelling staat niet meer open",
        "This order is no longer open",
        "Diese Bestellung ist nicht mehr offen",
        "Cette commande n’est plus ouverte",
    ),
    (
        "<p>{}</p>",
        "Afrekenen kan niet meer; geef de tafel vrij zodat hij weer bruikbaar is.",
        "Checkout is no longer possible; release the table so it can be used again.",
        "Bezahlen ist nicht mehr möglich; gib den Tisch frei, damit er wieder nutzbar ist.",
        "L’encaissement n’est plus possible ; libérez la table pour qu’elle soit de nouveau utilisable.",
    ),
    (
        '@click="geefTafelVrij()">{}</button>',
        "Tafel vrijgeven",
        "Release table",
        "Tisch freigeben",
        "Libérer la table",
    ),
    (
        "{}",
        "Laat de gast deze QR scannen",
        "Let the guest scan this QR code",
        "Lass den Gast diesen QR-Code scannen",
        "Laissez le client scanner ce QR code",
    ),
    (
        "{}",
        "Laat de gast scannen met zijn bitcoin-wallet",
        "Let the guest scan with their bitcoin wallet",
        "Lass den Gast mit seiner Bitcoin-Wallet scannen",
        "Laissez le client scanner avec son portefeuille bitcoin",
    ),
    (
        'alt="{}"',
        "QR-code voor de betaling",
        "QR code for the payment",
        "QR-Code für die Zahlung",
        "QR code pour le paiement",
    ),
    (
        "<p>{}</p>",
        "Wachten op de betaling. De tafel blijft staan tot het geld binnen is.",
        "Waiting for the payment. The table stays until the money has come in.",
        "Warten auf die Zahlung. Der Tisch bleibt bestehen, bis das Geld eingegangen ist.",
        "En attente du paiement. La table reste ouverte jusqu’à l’arrivée de l’argent.",
    ),
    (
        'afbrekenTafelBitcoin()">{}</button>',
        "Afbreken",
        "Cancel",
        "Abbrechen",
        "Interrompre",
    ),
    (
        'aria-label="{}">&minus;',
        "Minder",
        "Fewer",
        "Weniger",
        "Moins",
    ),
    ('aria-label="{}">+', "Meer", "More", "Mehr", "Plus"),
    (
        'aria-label="{}">&times;',
        "Van de tafel af",
        "Remove from table",
        "Vom Tisch entfernen",
        "Retirer de la table",
    ),
    (
        "<small>{}</small>",
        "naar de Kassa-tab",
        "to the Till tab",
        "zum Tab Kasse",
        "vers l’onglet Caisse",
    ),
    (
        "{}",
        "Tik een product aan: komt op %(naam)s",
        "Tap a product: it goes on %(naam)s",
        "Tippe ein Produkt an: es kommt auf %(naam)s",
        "Touchez un produit : il est ajouté à %(naam)s",
    ),
]

DEELSCHERMEN: list[tuple[str, str, str, str, str]] = [
    ('<label for="rek-fooi">{}</label>', "Fooi", "Tip", "Trinkgeld", "Pourboire"),
    (
        '@click="rekFooi()">{}</button>',
        "Op de rekening",
        "On the bill",
        "Auf die Rechnung",
        "Sur l’addition",
    ),
    (
        'placeholder="{}"',
        "bon mailen naar...",
        "email receipt to...",
        "Bon mailen an...",
        "envoyer le ticket à...",
    ),
    (
        '@click="rekMailBon()">{}</button>',
        "Mailen",
        "Email",
        "Per Mail senden",
        "Envoyer",
    ),
    ("@click=\"rekOpen('bon')\">{}</button>", "Bon", "Receipt", "Bon", "Ticket"),
    (
        "<strong>{}</strong>",
        "Verhuis-stand.",
        "Move mode.",
        "Umsetzmodus.",
        "Mode déplacement.",
    ),
    (
        "{}",
        "Kies op de kaart de nieuwe tafel. Een vrije tafel is meteen verhuisd, een bezette tafel vraagt eerst of je de rekeningen samenvoegt.",
        "Pick the new table on the map. Moving to a free table happens straight away. For an occupied table you are first asked whether to merge the bills.",
        "Wähle auf dem Plan den neuen Tisch. Ein freier Tisch ist sofort umgesetzt, bei einem belegten Tisch wirst du zuerst gefragt, ob du die Rechnungen zusammenlegst.",
        "Choisissez sur le plan la nouvelle table. Une table libre est déplacée tout de suite ; pour une table occupée, on vous demande d’abord si vous regroupez les additions.",
    ),
    (
        '<p class="k-tafelpaneel-uitleg">{}</p>',
        "Annuleren kan in de balk boven de kaart.",
        "You can cancel in the bar above the map.",
        "Abbrechen kannst du in der Leiste über dem Plan.",
        "Vous pouvez annuler dans la barre au-dessus du plan.",
    ),
]

VOET_EN_ANNULEREN: list[tuple[str, str, str, str, str]] = [
    ("{}", "1 regel", "1 line", "1 Position", "1 ligne"),
    ("{}", "%(aantal)s regels", "%(aantal)s lines", "%(aantal)s Positionen", "%(aantal)s lignes"),
    (
        '<span x-show="!deelBetaald(zaalActief)">{}</span>',
        "nog niets betaald",
        "nothing paid yet",
        "noch nichts bezahlt",
        "rien payé pour l’instant",
    ),
    (
        '<span class="k-tafelpaneel-label">{}</span>',
        "Nog te betalen",
        "Still to pay",
        "Noch zu zahlen",
        "Reste à payer",
    ),
    ("{}", "Afrekenen %(naam)s", "Checkout %(naam)s", "%(naam)s bezahlen", "Encaisser %(naam)s"),
    ("{}", "Pin op terminal", "Card on terminal", "Karte am Terminal", "Carte sur le terminal"),
    ("{}", "'Pin'", "'Card'", "'Karte'", "'Carte'"),
    ("<span>{}</span>", "Contant", "Cash", "Bar", "Espèces"),
    ('@click="startVerhuizen()">{}</button>', "Verhuizen", "Move", "Umsetzen", "Déplacer"),
    ('@click="openSplitsen()">{}</button>', "Splitsen", "Split", "Teilen", "Diviser"),
    ("{}", "Betaald, contant", "Paid, cash", "Bezahlt, bar", "Payé, espèces"),
    ("{}", "Betaald, pin", "Paid, card", "Bezahlt, Karte", "Payé, carte"),
    (
        "{}",
        "Betaald, %(methode)s",
        "Paid, %(methode)s",
        "Bezahlt, %(methode)s",
        "Payé, %(methode)s",
    ),
    ("{}", "Betaald, bitcoin", "Paid, bitcoin", "Bezahlt, Bitcoin", "Payé, bitcoin"),
    ("@click=\"rekOpen('fooi')\">{}</button>", "Fooi", "Tip", "Trinkgeld", "Pourboire"),
    ("@click=\"rekOpen('meer')\">{}</button>", "Meer", "More", "Mehr", "Plus"),
    ("{}", "%(naam)s annuleren?", "Cancel %(naam)s?", "%(naam)s stornieren?", "Annuler %(naam)s ?"),
    (
        "{}",
        "%(bedrag)s wordt niet afgerekend en verdwijnt van de tafel.",
        "%(bedrag)s will not be charged and is removed from the table.",
        "%(bedrag)s wird nicht abgerechnet und verschwindet vom Tisch.",
        "%(bedrag)s ne sera pas encaissé et disparaît de la table.",
    ),
    ('<label for="k-annuleer-reden">{}</label>', "Reden", "Reason", "Grund", "Motif"),
    (
        'placeholder="{}"',
        "Anders aangeslagen",
        "Rung up differently",
        "Anders erfasst",
        "Saisi autrement",
    ),
    (
        '@click="annuleerTafel()">{}</button>',
        "Tafel annuleren",
        "Cancel table",
        "Tisch stornieren",
        "Annuler la table",
    ),
]


@override_settings(ALLOWED_HOSTS=["*"])
class TafelpaneelLanguageTests(TaalPaginaTests):
    """Het tafelpaneel staat als template in het verkoopscherm (/)."""

    @staticmethod
    def compact(tekst: str) -> str:
        return re.sub(r"\s*([<>])\s*", r"\1", " ".join(tekst.split()))

    def bevat(self, html: str, tekst: str) -> bool:
        """In Alpine-tekst zet escapejs een koppelteken om naar \\u002D."""
        tekst = self.compact(tekst)
        return tekst in html or tekst.replace("-", "\\u002D") in html

    def controleer_rijen(self, rijen: list[tuple[str, str, str, str, str]]) -> None:
        for kolom, taal in enumerate(TALEN, start=1):
            html = self.compact(self.pagina(taal, "/"))
            for rij in rijen:
                tekst = rij[0].format(rij[kolom])
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertTrue(self.bevat(html, tekst))
                    if taal != "nl" and rij[kolom] != rij[1]:
                        self.assertFalse(self.bevat(html, rij[0].format(rij[1])))

    def test_kop_en_wachten_in_vier_talen(self) -> None:
        self.controleer_rijen(KOP_EN_WACHTEN)

    def test_deelschermen_in_vier_talen(self) -> None:
        self.controleer_rijen(DEELSCHERMEN)

    def test_voet_en_annuleren_in_vier_talen(self) -> None:
        self.controleer_rijen(VOET_EN_ANNULEREN)
