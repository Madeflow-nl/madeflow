"""Afhaalscherm van de kassa in vier talen (BO02T045 e.v.)."""

from __future__ import annotations

import re

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

# Lijst, kaarten, bevestiging en de wachtschermen (BO02T045, BO02T046).
LIJST_EN_WACHT = {
    "nl": [
        '<p class="k-afhaal-status">Laden...</p>',
        '<span class="k-empty-title">Geen afhaal-bestellingen</span>',
        "<span>Er staan vandaag geen bestellingen klaar om af te halen.</span>",
        "'Al betaald' : (order.is_on_account ? 'Op rekening' : ('Nog te betalen · %(bedrag)s'.split(",
        '@click="closeCard()" aria-label="Sluiten">',
        '<span class="k-paid-big">Afgehaald</span>',
        ">Laat de klant deze QR scannen met zijn bitcoin-wallet.</p>",
        'alt="QR-code voor een bitcoin-betaling"',
        '@click="cancelBitcoin()">Afbreken</button>',
        ">Laat de klant deze QR scannen om te betalen.</p>",
        'alt="QR-code voor betaling"',
        '@click="cancelQr()">Afbreken</button>',
        "<strong>Volg de pinterminal</strong>",
        "De klant kan nu pinnen.",
        ">Wachten op betaling...</p>",
        "pinCancelling ? 'Afbreken...' : 'Pinnen afbreken'\"> Pinnen afbreken </button>",
        "De pinautomaat reageert al anderhalve minuut niet. Afbreken kan, de bestelling blijft staan.",
        "<strong>Welke pinautomaat hoort bij dit toestel?</strong>",
        '<p class="k-pin-hint">Dit toestel onthoudt je keuze.</p>',
        'pinKiesOrder = null;">Terug</button>',
    ],
    "en": [
        '<p class="k-afhaal-status">Loading...</p>',
        '<span class="k-empty-title">No collection orders</span>',
        "<span>There are no orders ready for collection today.</span>",
        "'Already paid' : (order.is_on_account ? 'On account' : ('Still to pay · %(bedrag)s'.split(",
        '@click="closeCard()" aria-label="Close">',
        '<span class="k-paid-big">Collected</span>',
        ">Let the customer scan this QR code with their bitcoin wallet.</p>",
        'alt="QR code for a bitcoin payment"',
        '@click="cancelBitcoin()">Cancel</button>',
        ">Let the customer scan this QR code to pay.</p>",
        'alt="QR code for payment"',
        '@click="cancelQr()">Cancel</button>',
        "<strong>Follow the card terminal</strong>",
        "The customer can pay by card now.",
        ">Waiting for payment...</p>",
        "pinCancelling ? 'Cancelling...' : 'Cancel card payment'\"> Cancel card payment </button>",
        "The card terminal has not responded for a minute and a half. You can cancel; the order stays open.",
        "<strong>Which card terminal belongs to this device?</strong>",
        '<p class="k-pin-hint">This device remembers your choice.</p>',
        'pinKiesOrder = null;">Back</button>',
    ],
    "de": [
        '<p class="k-afhaal-status">Wird geladen...</p>',
        '<span class="k-empty-title">Keine Abholbestellungen</span>',
        "<span>Heute stehen keine Bestellungen zur Abholung bereit.</span>",
        "'Bereits bezahlt' : (order.is_on_account ? 'Auf Rechnung' : ('Noch zu bezahlen · %(bedrag)s'.split(",
        '@click="closeCard()" aria-label="Schließen">',
        '<span class="k-paid-big">Abgeholt</span>',
        ">Lass den Kunden diesen QR-Code mit seiner Bitcoin-Wallet scannen.</p>",
        'alt="QR-Code für eine Bitcoin-Zahlung"',
        '@click="cancelBitcoin()">Abbrechen</button>',
        ">Lass den Kunden diesen QR-Code scannen, um zu bezahlen.</p>",
        'alt="QR-Code für die Zahlung"',
        '@click="cancelQr()">Abbrechen</button>',
        "<strong>Folge dem Kartenterminal</strong>",
        "Der Kunde kann jetzt mit Karte bezahlen.",
        ">Warten auf die Zahlung...</p>",
        "pinCancelling ? 'Wird abgebrochen...' : 'Kartenzahlung abbrechen'\"> Kartenzahlung abbrechen </button>",
        "Das Kartenterminal reagiert seit anderthalb Minuten nicht. Du kannst abbrechen, die Bestellung bleibt bestehen.",
        "<strong>Welches Kartenterminal gehört zu diesem Gerät?</strong>",
        '<p class="k-pin-hint">Dieses Gerät merkt sich deine Wahl.</p>',
        'pinKiesOrder = null;">Zurück</button>',
    ],
    "fr": [
        '<p class="k-afhaal-status">Chargement...</p>',
        '<span class="k-empty-title">Aucune commande à retirer</span>',
        "<span>Aucune commande n’est prête à être retirée aujourd’hui.</span>",
        "'Déjà payé' : (order.is_on_account ? 'Sur facture' : ('Reste à payer · %(bedrag)s'.split(",
        '@click="closeCard()" aria-label="Fermer">',
        '<span class="k-paid-big">Retirée</span>',
        ">Laissez le client scanner ce QR code avec son portefeuille bitcoin.</p>",
        'alt="QR code pour un paiement en bitcoin"',
        '@click="cancelBitcoin()">Interrompre</button>',
        ">Laissez le client scanner ce QR code pour payer.</p>",
        'alt="QR code de paiement"',
        '@click="cancelQr()">Interrompre</button>',
        "<strong>Suivez le terminal de paiement</strong>",
        "Le client peut maintenant payer par carte.",
        ">En attente du paiement...</p>",
        "pinCancelling ? 'Interruption en cours...' : 'Interrompre le paiement par carte'\"> Interrompre le paiement par carte </button>",
        "Le terminal de paiement ne répond plus depuis une minute et demie. Vous pouvez interrompre, la commande est conservée.",
        "<strong>Quel terminal de paiement correspond à cet appareil ?</strong>",
        '<p class="k-pin-hint">Cet appareil mémorise votre choix.</p>',
        'pinKiesOrder = null;">Retour</button>',
    ],
}

# Inhoud, extra artikelen, afhalen en betalen, en de sheet voor extra artikelen (BO02T047, BO02T048).
INHOUD_EN_BETALEN = {
    "nl": [
        "? 'Inhoud · gefactureerd, ligt vast' : 'Inhoud · pas aan wat de klant meeneemt'\">Inhoud · pas aan wat de klant meeneemt</span>",
        '@click="decLine(openOrder, line)" :disabled="line.quantity <= 1" aria-label="Minder">',
        '@click="incLine(openOrder, line)" aria-label="Meer">',
        "'tekst: “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)",
        ':disabled="openOrder.lines.length <= 1" aria-label="Verwijderen">',
        "<span>Nieuw totaal</span>",
        ">+ Extra artikelen</button>",
        "'waarvan %(bedrag)s extra artikelen'.split(",
        'Contant terug: <span x-text="euro(terugSaldo(openOrder))">',
        ">Bevestig contant terug</button>",
        '@click="markPickedUp(openOrder)">Markeer afgehaald</button>',
        ">Markeer afgehaald (op rekening)</button>",
        "<span>Te betalen</span>",
        "Staat er nog een bedrag op de pinautomaat? Druk het daar weg.",
        "Pin </button>",
        "Contant </button>",
        ">Pin zonder terminal</button>",
        ">+ Bon mailen</button>",
        'Bon e-mailen naar... <span class="k-pay-optional">(optioneel)</span>',
        'Na betalen gaat de order automatisch naar "afgehaald".',
        "Artikelen toevoegen <span",
        "Gefactureerd: extra's gaan op een losse bon.",
        "<span>Totaal wordt:</span>",
        '@click="closeUpsell()">Sluiten</button>',
        "invoiced ? 'Naar afrekenen' : 'Klaar'\">Klaar</button>",
    ],
    "en": [
        "? 'Contents · invoiced, fixed' : 'Contents · adjust what the customer takes'\">Contents · adjust what the customer takes</span>",
        '@click="decLine(openOrder, line)" :disabled="line.quantity <= 1" aria-label="Fewer">',
        '@click="incLine(openOrder, line)" aria-label="More">',
        "'text: “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)",
        ':disabled="openOrder.lines.length <= 1" aria-label="Remove">',
        "<span>New total</span>",
        ">+ Extra items</button>",
        "'of which %(bedrag)s extra items'.split(",
        'Cash back: <span x-text="euro(terugSaldo(openOrder))">',
        ">Confirm cash back</button>",
        '@click="markPickedUp(openOrder)">Mark as collected</button>',
        ">Mark as collected (on account)</button>",
        "<span>Amount due</span>",
        "Is there still an amount on the card terminal? Clear it there.",
        "Card </button>",
        "Cash </button>",
        ">Card without terminal</button>",
        ">+ Email receipt</button>",
        'Email receipt to... <span class="k-pay-optional">(optional)</span>',
        'After payment the order is automatically set to "collected".',
        "Add items <span",
        "Invoiced: extras go on a separate receipt.",
        "<span>Total will be:</span>",
        '@click="closeUpsell()">Close</button>',
        "invoiced ? 'Go to checkout' : 'Done'\">Done</button>",
    ],
    "de": [
        "? 'Inhalt · fakturiert, unveränderlich' : 'Inhalt · passe an, was der Kunde mitnimmt'\">Inhalt · passe an, was der Kunde mitnimmt</span>",
        '@click="decLine(openOrder, line)" :disabled="line.quantity <= 1" aria-label="Weniger">',
        '@click="incLine(openOrder, line)" aria-label="Mehr">',
        "'Text: “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)",
        ':disabled="openOrder.lines.length <= 1" aria-label="Entfernen">',
        "<span>Neue Gesamtsumme</span>",
        ">+ Zusätzliche Artikel</button>",
        "'davon %(bedrag)s zusätzliche Artikel'.split(",
        'Bargeld zurück: <span x-text="euro(terugSaldo(openOrder))">',
        ">Bargeld-Rückgabe bestätigen</button>",
        '@click="markPickedUp(openOrder)">Als abgeholt markieren</button>',
        ">Als abgeholt markieren (auf Rechnung)</button>",
        "<span>Zu zahlen</span>",
        "Steht noch ein Betrag auf dem Kartenterminal? Lösche ihn dort.",
        "Karte </button>",
        "Bar </button>",
        ">Karte ohne Terminal</button>",
        ">+ Bon per E-Mail senden</button>",
        'Bon per E-Mail senden an... <span class="k-pay-optional">(optional)</span>',
        "Nach der Zahlung wird die Bestellung automatisch auf „abgeholt“ gesetzt.",
        "Artikel hinzufügen <span",
        "Fakturiert: Zusätze kommen auf einen separaten Bon.",
        "<span>Gesamtbetrag wird:</span>",
        '@click="closeUpsell()">Schließen</button>',
        "invoiced ? 'Zur Kasse' : 'Fertig'\">Fertig</button>",
    ],
    "fr": [
        "? 'Contenu · facturé, non modifiable' : 'Contenu · ajustez ce que le client emporte'\">Contenu · ajustez ce que le client emporte</span>",
        '@click="decLine(openOrder, line)" :disabled="line.quantity <= 1" aria-label="Moins">',
        '@click="incLine(openOrder, line)" aria-label="Plus">',
        "'texte : “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)",
        ':disabled="openOrder.lines.length <= 1" aria-label="Retirer">',
        "<span>Nouveau total</span>",
        ">+ Articles supplémentaires</button>",
        "'dont %(bedrag)s d’articles supplémentaires'.split(",
        'Espèces à rendre : <span x-text="euro(terugSaldo(openOrder))">',
        ">Confirmer la remise d’espèces</button>",
        '@click="markPickedUp(openOrder)">Marquer comme retirée</button>',
        ">Marquer comme retirée (sur facture)</button>",
        "<span>Montant à payer</span>",
        "Un montant s’affiche-t-il encore sur le terminal de paiement ? Effacez-le sur le terminal.",
        "Carte </button>",
        "Espèces </button>",
        ">Carte sans terminal</button>",
        ">+ Envoyer le ticket par e-mail</button>",
        'Envoyer le ticket par e-mail à... <span class="k-pay-optional">(facultatif)</span>',
        "Après le paiement, la commande passe automatiquement à « retirée ».",
        "Ajouter des articles <span",
        "Facturé : les suppléments vont sur un ticket séparé.",
        "<span>Le total sera :</span>",
        '@click="closeUpsell()">Fermer</button>',
        "invoiced ? 'Passer en caisse' : 'Terminé'\">Terminé</button>",
    ],
}


@override_settings(ALLOWED_HOSTS=["*"])
class AfhaalLanguageTests(TaalPaginaTests):
    """Het afhaalpaneel staat in de schil van de kassa (/), naast verkoop en bestelling."""

    def afhaal_paneel(self, taal: str) -> str:
        html = self.pagina(taal, "/")
        begin = html.index('class="k-afhaal k-orders-panel"')
        return self.compact(html[begin : html.index("</section>", begin)])

    @staticmethod
    def compact(tekst: str) -> str:
        """Spaties rond tags weg: de opmaak van de hooks verschuift regeleinden."""
        return re.sub(r"\s*([<>])\s*", r"\1", " ".join(tekst.split()))

    def controleer_afhaal(self, pagina: dict[str, list[str]]) -> None:
        for taal, teksten in pagina.items():
            paneel = self.afhaal_paneel(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(self.compact(tekst), paneel)
                    if taal != "nl" and tekst not in pagina["nl"]:
                        for nl in pagina["nl"]:
                            if nl not in teksten:
                                self.assertNotIn(self.compact(nl), paneel)

    def test_lijst_en_wachtschermen_in_vier_talen(self) -> None:
        self.controleer_afhaal(LIJST_EN_WACHT)

    def test_inhoud_en_betalen_in_vier_talen(self) -> None:
        self.controleer_afhaal(INHOUD_EN_BETALEN)
