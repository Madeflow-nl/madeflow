"""Verkoopscherm van de kassa in vier talen (BO02T032 e.v.)."""

from __future__ import annotations

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

# Mandje (BO02T032, BO02T033): kop, regels, losse bon, totalen, acties en mobiele onderbalk.
MANDJE = {
    "nl": [
        'pos-section-title">Mandje</h2>',
        'aria-label="Mandje sluiten"',
        'k-losse-bon-tekst"> Losse bon voor <strong',
        "'(bij %(nummer)s)'.split(",
        'aria-label="Losse bon annuleren"',
        'aria-label="Minder"',
        'aria-label="Meer"',
        'aria-label="Verwijderen"',
        ">Tik een product aan om te beginnen.</div>",
        "'Subtotaal %(bedrag)s'.split(",
        "'btw %(bedrag)s'.split(",
        ">Afrekenen</button>",
        "Tafel opslaan",
        ">Mandje legen</button>",
        "'%(aantal)s product(en)'.split(",
        ">Rekening</button>",
    ],
    "en": [
        'pos-section-title">Basket</h2>',
        'aria-label="Close basket"',
        'k-losse-bon-tekst"> Separate receipt for <strong',
        "'(with %(nummer)s)'.split(",
        'aria-label="Cancel separate receipt"',
        'aria-label="Fewer"',
        'aria-label="More"',
        'aria-label="Remove"',
        ">Tap a product to get started.</div>",
        "'Subtotal %(bedrag)s'.split(",
        "'VAT %(bedrag)s'.split(",
        ">Checkout</button>",
        "Save table",
        ">Empty basket</button>",
        "'%(aantal)s product(s)'.split(",
        ">Bill</button>",
    ],
    "de": [
        'pos-section-title">Warenkorb</h2>',
        'aria-label="Warenkorb schließen"',
        'k-losse-bon-tekst"> Separater Bon für <strong',
        "'(zu %(nummer)s)'.split(",
        'aria-label="Separaten Bon abbrechen"',
        'aria-label="Weniger"',
        'aria-label="Mehr"',
        'aria-label="Entfernen"',
        ">Tippe auf ein Produkt, um zu beginnen.</div>",
        "'Zwischensumme %(bedrag)s'.split(",
        "'MwSt. %(bedrag)s'.split(",
        ">Bezahlen</button>",
        "Tisch speichern",
        ">Warenkorb leeren</button>",
        "'%(aantal)s Produkt(e)'.split(",
        ">Rechnung</button>",
    ],
    "fr": [
        'pos-section-title">Panier</h2>',
        'aria-label="Fermer le panier"',
        'k-losse-bon-tekst"> Ticket séparé pour <strong',
        "'(pour %(nummer)s)'.split(",
        'aria-label="Annuler le ticket séparé"',
        'aria-label="Moins"',
        'aria-label="Plus"',
        'aria-label="Retirer"',
        ">Touchez un produit pour commencer.</div>",
        "'Sous\\u002Dtotal %(bedrag)s'.split(",
        "'TVA %(bedrag)s'.split(",
        ">Encaisser</button>",
        "Enregistrer la table",
        ">Vider le panier</button>",
        "'%(aantal)s produit(s)'.split(",
        ">Addition</button>",
    ],
}


BETALEN = {
    "nl": [
        "Staat er nog een bedrag op de pinautomaat? Druk het daar weg.",
        "</svg> Terug </button>",
        '<span x-show="!pinIsSoftpos()">Pin</span>',
        "</svg> Contant </button>",
        ">Pin zonder terminal</button>",
        ">+ Bon mailen</button>",
        "Bon e-mailen naar... <span",
        ">Bezig met afrekenen...</p>",
        'x-show="!(result && result.offline)">Verkoop afgerond</div>',
        'x-show="result && result.offline" x-cloak>Verkoop bewaard</div>',
        "&middot; bon gemaild</span>",
        ">Nieuwe verkoop</button>",
        ">Opnieuw</button>",
        ">Terug naar mandje</button>",
    ],
    "en": [
        "Is there still an amount on the card terminal? Clear it there.",
        "</svg> Back </button>",
        '<span x-show="!pinIsSoftpos()">Card</span>',
        "</svg> Cash </button>",
        ">Card without terminal</button>",
        ">+ Email receipt</button>",
        "Email receipt to... <span",
        ">Processing payment...</p>",
        'x-show="!(result && result.offline)">Sale completed</div>',
        'x-show="result && result.offline" x-cloak>Sale saved</div>',
        "&middot; receipt emailed</span>",
        ">New sale</button>",
        ">Try again</button>",
        ">Back to basket</button>",
    ],
    "de": [
        "Steht noch ein Betrag auf dem Kartenterminal? Lösche ihn dort.",
        "</svg> Zurück </button>",
        '<span x-show="!pinIsSoftpos()">Karte</span>',
        "</svg> Bar </button>",
        ">Karte ohne Terminal</button>",
        ">+ Bon per E-Mail senden</button>",
        "Bon per E-Mail senden an... <span",
        ">Zahlung wird verarbeitet...</p>",
        'x-show="!(result && result.offline)">Verkauf abgeschlossen</div>',
        'x-show="result && result.offline" x-cloak>Verkauf gespeichert</div>',
        "&middot; Bon per E-Mail gesendet</span>",
        ">Neuer Verkauf</button>",
        ">Erneut versuchen</button>",
        ">Zurück zum Warenkorb</button>",
    ],
    "fr": [
        "Un montant s’affiche-t-il encore sur le terminal de paiement ? Effacez-le sur le terminal.",
        "</svg> Retour </button>",
        '<span x-show="!pinIsSoftpos()">Carte</span>',
        "</svg> Espèces </button>",
        ">Carte sans terminal</button>",
        ">+ Envoyer le ticket par e-mail</button>",
        "Envoyer le ticket par e-mail à... <span",
        ">Paiement en cours...</p>",
        'x-show="!(result && result.offline)">Vente terminée</div>',
        'x-show="result && result.offline" x-cloak>Vente enregistrée</div>',
        "&middot; ticket envoyé par e-mail</span>",
        ">Nouvelle vente</button>",
        ">Réessayer</button>",
        ">Retour au panier</button>",
    ],
}


PINNEN = {
    "nl": [
        '">Laat de klant deze QR scannen om te betalen</p>',
        'alt="QR-code voor betaling"',
        '">Laat de klant deze QR scannen met zijn bitcoin-wallet</p>',
        'alt="QR-code voor een bitcoin-betaling"',
        'cancelQrSale()"> Annuleren </button>',
        "pinCancelling ? 'Annuleren...' : 'Annuleren'\"> Annuleren </button>",
        'k-term-lead">Welke pinautomaat hoort bij dit toestel?</p>',
        'k-term-hint">Dit iPad onthoudt je keuze.</p>',
        "<strong>Volg de pinautomaat</strong>",
        "De klant kan nu pinnen. </p>",
        'k-qr-wait">Wachten op de terminal...</p>',
        ">De pinautomaat reageert niet.</p>",
        "<strong>Geen reactie van de terminal</strong>",
        ">We controleren nog of de terminal zelf afrondt.</small>",
        ">We geven de terminal eerst vrij...</small>",
        'k-retour-title">Op welke tafel?</h3>',
        "Een vrije tafel wordt geopend met dit mandje; op een bezette tafel komen de regels erbij. </p>",
        ">Tafels laden...</p>",
        ">Er zijn nog geen tafels. De eigenaar tekent de zaal via Zaal bewerken.</p>",
        'k-qr-wait">Wachten op betaling...</p>',
    ],
    "en": [
        '">Let the customer scan this QR code to pay</p>',
        'alt="QR code for payment"',
        '">Let the customer scan this QR code with their bitcoin wallet</p>',
        'alt="QR code for a bitcoin payment"',
        'cancelQrSale()"> Cancel </button>',
        "pinCancelling ? 'Cancelling...' : 'Cancel'\"> Cancel </button>",
        'k-term-lead">Which card terminal belongs to this device?</p>',
        'k-term-hint">This iPad remembers your choice.</p>',
        "<strong>Follow the card terminal</strong>",
        "The customer can pay by card now. </p>",
        'k-qr-wait">Waiting for the terminal...</p>',
        ">The card terminal is not responding.</p>",
        "<strong>No response from the terminal</strong>",
        ">We are still checking whether the terminal completes the payment by itself.</small>",
        ">We are releasing the terminal first...</small>",
        'k-retour-title">On which table?</h3>',
        "A free table is opened with this basket; on an occupied table the lines are added. </p>",
        ">Loading tables...</p>",
        ">There are no tables yet. The owner draws the room via Edit room.</p>",
        'k-qr-wait">Waiting for payment...</p>',
    ],
    "de": [
        '">Lass den Kunden diesen QR-Code scannen, um zu bezahlen</p>',
        'alt="QR-Code für die Zahlung"',
        '">Lass den Kunden diesen QR-Code mit seiner Bitcoin-Wallet scannen</p>',
        'alt="QR-Code für eine Bitcoin-Zahlung"',
        'cancelQrSale()"> Abbrechen </button>',
        "pinCancelling ? 'Wird abgebrochen...' : 'Abbrechen'\"> Abbrechen </button>",
        'k-term-lead">Welches Kartenterminal gehört zu diesem Gerät?</p>',
        'k-term-hint">Dieses iPad merkt sich deine Wahl.</p>',
        "<strong>Folge dem Kartenterminal</strong>",
        "Der Kunde kann jetzt mit Karte bezahlen. </p>",
        'k-qr-wait">Warten auf das Terminal...</p>',
        ">Das Kartenterminal reagiert nicht.</p>",
        "<strong>Keine Reaktion vom Terminal</strong>",
        ">Wir prüfen noch, ob das Terminal die Zahlung selbst abschließt.</small>",
        ">Wir geben zuerst das Terminal frei...</small>",
        'k-retour-title">Auf welchem Tisch?</h3>',
        "Ein freier Tisch wird mit diesem Warenkorb geöffnet; auf einem besetzten Tisch kommen die Positionen dazu. </p>",
        ">Tische werden geladen...</p>",
        ">Es gibt noch keine Tische. Der Inhaber zeichnet den Gastraum über Gastraum bearbeiten.</p>",
        'k-qr-wait">Warten auf die Zahlung...</p>',
    ],
    "fr": [
        '">Laissez le client scanner ce QR code pour payer</p>',
        'alt="QR code de paiement"',
        '">Laissez le client scanner ce QR code avec son portefeuille bitcoin</p>',
        'alt="QR code pour un paiement en bitcoin"',
        'cancelQrSale()"> Interrompre </button>',
        "pinCancelling ? 'Interruption en cours...' : 'Interrompre'\"> Interrompre </button>",
        'k-term-lead">Quel terminal de paiement correspond à cet appareil ?</p>',
        'k-term-hint">Cet iPad mémorise votre choix.</p>',
        "<strong>Suivez le terminal de paiement</strong>",
        "Le client peut maintenant payer par carte. </p>",
        'k-qr-wait">En attente du terminal...</p>',
        ">Le terminal de paiement ne répond pas.</p>",
        "<strong>Aucune réponse du terminal</strong>",
        ">Nous vérifions encore si le terminal termine le paiement de lui-même.</small>",
        ">Nous libérons d’abord le terminal...</small>",
        'k-retour-title">Sur quelle table ?</h3>',
        "Une table libre est ouverte avec ce panier ; sur une table occupée, les lignes sont ajoutées. </p>",
        ">Chargement des tables...</p>",
        ">Il n’y a pas encore de tables. Le propriétaire dessine la salle via Modifier la salle.</p>",
        'k-qr-wait">En attente du paiement...</p>',
    ],
}

# Mandjeregel zonder product (BO02T063).
VRIJ_BEDRAG = {
    "nl": ["%(aantal)s× Vrij bedrag'"],
    "en": ["%(aantal)s× Custom amount'"],
    "de": ["%(aantal)s× Freier Betrag'"],
    "fr": ["%(aantal)s× Montant libre'"],
}


@override_settings(ALLOWED_HOSTS=["*"])
class VerkoopLanguageTests(TaalPaginaTests):
    """Het verkoopscherm is het startscherm van de kassa (/)."""

    def verkoop_paneel(self, taal: str) -> str:
        """Het mandje, de mobiele onderbalk en de tafel-opslaan-sheet van het verkoopscherm."""
        html = self.pagina(taal, "/")
        mandje = html.index('class="pos-summary-inner"')
        voet = html.index('class="pos-mobile-footer"')
        return (
            html[mandje : html.index("k-opentafels-backdrop", mandje)]
            + html[
                voet : html.index(
                    "</template>",
                    html.index('@click="closeSaveTable()"', html.index("k-tafel-chips", voet)),
                )
            ]
        )

    def controleer_verkoop(self, pagina: dict[str, list[str]]) -> None:
        """Alleen het mandjepaneel van het verkoopscherm: het tafelpaneel erboven en de panelen
        ernaast (bestelling, afhalen) delen veel Nederlandse teksten en zijn nog niet vertaald."""
        for taal, teksten in pagina.items():
            paneel = self.verkoop_paneel(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(" ".join(tekst.split()), paneel)
                    if taal != "nl" and tekst not in pagina["nl"]:
                        for nl in pagina["nl"]:
                            if nl not in teksten:
                                self.assertNotIn(" ".join(nl.split()), paneel)

    def test_mandje_in_vier_talen(self) -> None:
        self.controleer_verkoop(MANDJE)

    def test_betalen_in_vier_talen(self) -> None:
        self.controleer_verkoop(BETALEN)

    def test_wachtschermen_in_vier_talen(self) -> None:
        self.controleer_verkoop(PINNEN)

    def test_vrij_bedrag_in_vier_talen(self) -> None:
        self.controleer_verkoop(VRIJ_BEDRAG)
