"""Bestelling opnemen aan de kassa in vier talen (BO02T051 e.v.)."""

from __future__ import annotations

import re

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

# Klant en levering (BO02T051, BO02T052).
KLANT_EN_LEVERING = {
    "nl": [
        '<span class="k-block-cap">Klant</span>',
        "@click=\"customerType = 'existing'\">Bestaande klant</button>",
        "@click=\"customerType = 'new'\">Nieuwe klant</button>",
        'clearCustomer()">Anoniem</button>',
        'placeholder="Zoek op naam, e-mail of telefoon..."',
        '@click="clearCustomer()">wijzigen</button>',
        'placeholder="Naam" x-model="newCustomer.name"',
        'placeholder="E-mail" x-model="newCustomer.email"',
        'placeholder="Telefoon (optioneel)"',
        "? 'Deze klant bestaat al' : 'Meerdere klanten met deze gegevens'",
        'aria-label="Gebruik deze bestaande klant">Gebruik deze klant</button>',
        '<span class="k-block-cap">Levering</span>',
        'loadSlots()">Afhalen</button>',
        "@click=\"fulfilmentType = 'delivery'\">Bezorgen</button>",
        '<option value="">Kies afhaallocatie...</option>',
        '<span class="k-block-cap">Kies een tijdslot</span>',
        ">Tijden laden...</p>",
        'placeholder="Straat + huisnummer"',
        'placeholder="Postcode" x-model="address.postcode"',
        'placeholder="Plaats" x-model="address.city"',
    ],
    "en": [
        '<span class="k-block-cap">Customer</span>',
        "@click=\"customerType = 'existing'\">Existing customer</button>",
        "@click=\"customerType = 'new'\">New customer</button>",
        'clearCustomer()">Anonymous</button>',
        'placeholder="Search by name, email or phone..."',
        '@click="clearCustomer()">change</button>',
        'placeholder="Name" x-model="newCustomer.name"',
        'placeholder="Email" x-model="newCustomer.email"',
        'placeholder="Phone (optional)"',
        "? 'This customer already exists' : 'Several customers with these details'",
        'aria-label="Use this existing customer">Use this customer</button>',
        '<span class="k-block-cap">Collection or delivery</span>',
        'loadSlots()">Collection</button>',
        "@click=\"fulfilmentType = 'delivery'\">Delivery</button>",
        '<option value="">Choose collection point...</option>',
        '<span class="k-block-cap">Choose a time slot</span>',
        ">Loading times...</p>",
        'placeholder="Street and house number"',
        'placeholder="Postcode" x-model="address.postcode"',
        'placeholder="Town" x-model="address.city"',
    ],
    "de": [
        '<span class="k-block-cap">Kunde</span>',
        "@click=\"customerType = 'existing'\">Bestehender Kunde</button>",
        "@click=\"customerType = 'new'\">Neuer Kunde</button>",
        'clearCustomer()">Anonym</button>',
        'placeholder="Suche nach Name, E-Mail oder Telefon..."',
        '@click="clearCustomer()">ändern</button>',
        'placeholder="Name" x-model="newCustomer.name"',
        'placeholder="E-Mail" x-model="newCustomer.email"',
        'placeholder="Telefon (optional)"',
        "? 'Dieser Kunde existiert bereits' : 'Mehrere Kunden mit diesen Angaben'",
        'aria-label="Diesen bestehenden Kunden verwenden">Diesen Kunden verwenden</button>',
        '<span class="k-block-cap">Abholung oder Lieferung</span>',
        'loadSlots()">Abholung</button>',
        "@click=\"fulfilmentType = 'delivery'\">Lieferung</button>",
        '<option value="">Abholort wählen...</option>',
        '<span class="k-block-cap">Wähle ein Zeitfenster</span>',
        ">Zeiten werden geladen...</p>",
        'placeholder="Straße und Hausnummer"',
        'placeholder="Postleitzahl" x-model="address.postcode"',
        'placeholder="Ort" x-model="address.city"',
    ],
    "fr": [
        '<span class="k-block-cap">Client</span>',
        "@click=\"customerType = 'existing'\">Client existant</button>",
        "@click=\"customerType = 'new'\">Nouveau client</button>",
        'clearCustomer()">Anonyme</button>',
        'placeholder="Rechercher par nom, e-mail ou téléphone..."',
        '@click="clearCustomer()">modifier</button>',
        'placeholder="Nom" x-model="newCustomer.name"',
        'placeholder="E-mail" x-model="newCustomer.email"',
        'placeholder="Téléphone (facultatif)"',
        "? 'Ce client existe déjà' : 'Plusieurs clients avec ces informations'",
        'aria-label="Utiliser ce client existant">Utiliser ce client</button>',
        '<span class="k-block-cap">Retrait ou livraison</span>',
        'loadSlots()">Retrait</button>',
        "@click=\"fulfilmentType = 'delivery'\">Livraison</button>",
        '<option value="">Choisissez un point de retrait...</option>',
        '<span class="k-block-cap">Choisissez un créneau horaire</span>',
        ">Chargement des horaires...</p>",
        'placeholder="Rue et numéro"',
        'placeholder="Code postal" x-model="address.postcode"',
        'placeholder="Ville" x-model="address.city"',
    ],
}

# Opmerkingen, mandje, betalen en opslaan (BO02T053).
MANDJE_EN_OPSLAAN = {
    "nl": [
        'for="k-bestelling-notes">Opmerkingen (optioneel)</label>',
        "placeholder=\"Bijv. 'graag dun gesneden'\"",
        '<p class="k-hint">Een optionele notitie bij deze bestelling voor de bakkerij.</p>',
        '<h2 class="pos-section-title">Mandje</h2>',
        "x-text=\"'%(aantal)s regel(s)'.split('%(aantal)s').join(orderLineCount)\"",
        '@click="cartOpen = false; placeError = \'\'" aria-label="Mandje sluiten">',
        '@click="decQty(i)" aria-label="Minder">',
        '@click="incQty(i)" aria-label="Meer">',
        '@click="removeOrderLine(i); placeError = \'\'" aria-label="Verwijderen">',
        'class="pos-empty">Tik een product aan om te beginnen.</div>',
        '<span>Subtotaal</span><span x-text="formatPrice(subtotalExcl)">',
        '<span>Btw</span><span x-text="formatPrice(btwAmount)">',
        '<span>Totaal</span><span class="pos-total-amount" x-text="formatPrice(orderTotal)">',
        'for="k-bestelling-payment">Betaling</label>',
        '<option value="later">Betaalt bij afhalen</option>',
        '<option value="contant">Contant (nu)</option>',
        '<option value="pin">Pin (nu)</option>',
        "x-cloak>Bezig met opslaan...</p>",
        '@click="placeOrder()">Bestelling opslaan</button>',
        '@click="clearCart()">Mandje legen</button>',
        'class="k-paid-big">Bestelling opgeslagen</div>',
        '@click="newOrder()">Nieuwe bestelling</button>',
        "x-text=\"'%(aantal)s product(en)'.split('%(aantal)s').join(orderLineCount)\"",
        '(cartOpen = true)">Opslaan</button>',
    ],
    "en": [
        'for="k-bestelling-notes">Notes (optional)</label>',
        "placeholder=\"E.g. 'sliced thin, please'\"",
        '<p class="k-hint">An optional note on this order for the bakery.</p>',
        '<h2 class="pos-section-title">Basket</h2>',
        "x-text=\"'%(aantal)s line(s)'.split('%(aantal)s').join(orderLineCount)\"",
        '@click="cartOpen = false; placeError = \'\'" aria-label="Close basket">',
        '@click="decQty(i)" aria-label="Fewer">',
        '@click="incQty(i)" aria-label="More">',
        '@click="removeOrderLine(i); placeError = \'\'" aria-label="Remove">',
        'class="pos-empty">Tap a product to get started.</div>',
        '<span>Subtotal</span><span x-text="formatPrice(subtotalExcl)">',
        '<span>VAT</span><span x-text="formatPrice(btwAmount)">',
        '<span>Total</span><span class="pos-total-amount" x-text="formatPrice(orderTotal)">',
        'for="k-bestelling-payment">Payment</label>',
        '<option value="later">Pays on collection</option>',
        '<option value="contant">Cash (now)</option>',
        '<option value="pin">Card (now)</option>',
        "x-cloak>Saving...</p>",
        '@click="placeOrder()">Save order</button>',
        '@click="clearCart()">Empty basket</button>',
        'class="k-paid-big">Order saved</div>',
        '@click="newOrder()">New order</button>',
        "x-text=\"'%(aantal)s product(s)'.split('%(aantal)s').join(orderLineCount)\"",
        '(cartOpen = true)">Save</button>',
    ],
    "de": [
        'for="k-bestelling-notes">Anmerkungen (optional)</label>',
        'placeholder="z. B. „bitte dünn geschnitten“"',
        '<p class="k-hint">Eine optionale Notiz zu dieser Bestellung für die Bäckerei.</p>',
        '<h2 class="pos-section-title">Warenkorb</h2>',
        "x-text=\"'%(aantal)s Position(en)'.split('%(aantal)s').join(orderLineCount)\"",
        '@click="cartOpen = false; placeError = \'\'" aria-label="Warenkorb schließen">',
        '@click="decQty(i)" aria-label="Weniger">',
        '@click="incQty(i)" aria-label="Mehr">',
        '@click="removeOrderLine(i); placeError = \'\'" aria-label="Entfernen">',
        'class="pos-empty">Tippe auf ein Produkt, um zu beginnen.</div>',
        '<span>Zwischensumme</span><span x-text="formatPrice(subtotalExcl)">',
        '<span>MwSt.</span><span x-text="formatPrice(btwAmount)">',
        '<span>Summe</span><span class="pos-total-amount" x-text="formatPrice(orderTotal)">',
        'for="k-bestelling-payment">Zahlung</label>',
        '<option value="later">Zahlt bei Abholung</option>',
        '<option value="contant">Bar (jetzt)</option>',
        '<option value="pin">Karte (jetzt)</option>',
        "x-cloak>Wird gespeichert...</p>",
        '@click="placeOrder()">Bestellung speichern</button>',
        '@click="clearCart()">Warenkorb leeren</button>',
        'class="k-paid-big">Bestellung gespeichert</div>',
        '@click="newOrder()">Neue Bestellung</button>',
        "x-text=\"'%(aantal)s Produkt(e)'.split('%(aantal)s').join(orderLineCount)\"",
        '(cartOpen = true)">Speichern</button>',
    ],
    "fr": [
        'for="k-bestelling-notes">Remarques (facultatif)</label>',
        'placeholder="p. ex. « tranché finement, s’il vous plaît »"',
        '<p class="k-hint">Une note facultative sur cette commande pour la boulangerie.</p>',
        '<h2 class="pos-section-title">Panier</h2>',
        "x-text=\"'%(aantal)s ligne(s)'.split('%(aantal)s').join(orderLineCount)\"",
        '@click="cartOpen = false; placeError = \'\'" aria-label="Fermer le panier">',
        '@click="decQty(i)" aria-label="Moins">',
        '@click="incQty(i)" aria-label="Plus">',
        '@click="removeOrderLine(i); placeError = \'\'" aria-label="Retirer">',
        'class="pos-empty">Touchez un produit pour commencer.</div>',
        '<span>Sous-total</span><span x-text="formatPrice(subtotalExcl)">',
        '<span>TVA</span><span x-text="formatPrice(btwAmount)">',
        '<span>Total</span><span class="pos-total-amount" x-text="formatPrice(orderTotal)">',
        'for="k-bestelling-payment">Paiement</label>',
        '<option value="later">Paiera au retrait</option>',
        '<option value="contant">Espèces (maintenant)</option>',
        '<option value="pin">Carte (maintenant)</option>',
        "x-cloak>Enregistrement en cours...</p>",
        '@click="placeOrder()">Enregistrer la commande</button>',
        '@click="clearCart()">Vider le panier</button>',
        'class="k-paid-big">Commande enregistrée</div>',
        '@click="newOrder()">Nouvelle commande</button>',
        "x-text=\"'%(aantal)s produit(s)'.split('%(aantal)s').join(orderLineCount)\"",
        '(cartOpen = true)">Enregistrer</button>',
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
class BestellingLanguageTests(TaalPaginaTests):
    """Het bestelpaneel staat in de schil van de kassa (/), naast verkoop en afhalen."""

    def bestel_paneel(self, taal: str) -> str:
        html = self.pagina(taal, "/")
        begin = html.index('x-data="kassaBestelling()"')
        return self.compact(html[begin : html.index("</section>", begin)])

    @staticmethod
    def compact(tekst: str) -> str:
        """Spaties rond tags weg: de opmaak van de hooks verschuift regeleinden."""
        return re.sub(r"\s*([<>])\s*", r"\1", " ".join(tekst.split()))

    def controleer_bestelling(self, pagina: dict[str, list[str]]) -> None:
        for taal, teksten in pagina.items():
            paneel = self.bestel_paneel(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(self.compact(tekst), paneel)
                    if taal != "nl" and tekst not in pagina["nl"]:
                        for nl in pagina["nl"]:
                            if nl not in teksten:
                                self.assertNotIn(self.compact(nl), paneel)

    def test_klant_en_levering_in_vier_talen(self) -> None:
        self.controleer_bestelling(KLANT_EN_LEVERING)

    def test_mandje_en_opslaan_in_vier_talen(self) -> None:
        self.controleer_bestelling(MANDJE_EN_OPSLAAN)

    def test_vrij_bedrag_in_vier_talen(self) -> None:
        self.controleer_bestelling(VRIJ_BEDRAG)
