"""Geschiedenis van de kassa in vier talen (BO02T055 e.v.)."""

from __future__ import annotations

import re

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

# Lijst, opengeklapte verkoop en retourblad (BO02T055).
LIJST_EN_RETOUR = {
    "nl": [
        '<p class="k-afhaal-status">Laden...</p>',
        '<span class="k-empty-title">Geschiedenis</span>',
        "<span>Nog geen verkopen deze week.</span>",
        '<span class="k-hist-refunded">Geretourneerd</span>',
        '<span class="k-afhaal-content-cap">Inhoud van deze verkoop</span>',
        "x-text=\"'tekst: “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)\"",
        'order.lines.length === 0">Geen regels beschikbaar.</p>',
        '@click.stop="openRetour(order)">Geld teruggeven (retour)</button>',
        '<h3 class="k-retour-title">Retour <span x-text="retourOrder && retourOrder.order_number">',
        'for="k-retour-reden">Reden retour</label>',
        'placeholder="Bijv. verkeerd aangeslagen"',
        '<span class="k-block-cap">Terugbetaling</span>',
        'x-model="retourMethode">Contant</label>',
        'x-model="retourMethode" :disabled="!mollieAvailable(retourOrder)">Mollie-terugstort <span class="k-hint" x-show="!mollieAvailable(retourOrder)">(alleen bij online betaling)</span>',
        '@click="confirmRetour()">Bevestig retour</button>',
        '@click="closeRetour()">Annuleren</button>',
    ],
    "en": [
        '<p class="k-afhaal-status">Loading...</p>',
        '<span class="k-empty-title">History</span>',
        "<span>No sales yet this week.</span>",
        '<span class="k-hist-refunded">Returned</span>',
        '<span class="k-afhaal-content-cap">Contents of this sale</span>',
        "x-text=\"'text: “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)\"",
        'order.lines.length === 0">No lines available.</p>',
        '@click.stop="openRetour(order)">Give money back (return)</button>',
        '<h3 class="k-retour-title">Return <span x-text="retourOrder && retourOrder.order_number">',
        'for="k-retour-reden">Reason for return</label>',
        'placeholder="E.g. rung up wrongly"',
        '<span class="k-block-cap">Refund</span>',
        'x-model="retourMethode">Cash</label>',
        'x-model="retourMethode" :disabled="!mollieAvailable(retourOrder)">Mollie refund <span class="k-hint" x-show="!mollieAvailable(retourOrder)">(only for online payments)</span>',
        '@click="confirmRetour()">Confirm return</button>',
        '@click="closeRetour()">Cancel</button>',
    ],
    "de": [
        '<p class="k-afhaal-status">Wird geladen...</p>',
        '<span class="k-empty-title">Verlauf</span>',
        "<span>Diese Woche noch keine Verkäufe.</span>",
        '<span class="k-hist-refunded">Retourniert</span>',
        '<span class="k-afhaal-content-cap">Inhalt dieses Verkaufs</span>',
        "x-text=\"'Text: “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)\"",
        'order.lines.length === 0">Keine Positionen verfügbar.</p>',
        '@click.stop="openRetour(order)">Geld zurückgeben (Retoure)</button>',
        '<h3 class="k-retour-title">Retoure <span x-text="retourOrder && retourOrder.order_number">',
        'for="k-retour-reden">Grund der Retoure</label>',
        'placeholder="z. B. falsch gebucht"',
        '<span class="k-block-cap">Rückerstattung</span>',
        'x-model="retourMethode">Bar</label>',
        'x-model="retourMethode" :disabled="!mollieAvailable(retourOrder)">Mollie-Rückzahlung <span class="k-hint" x-show="!mollieAvailable(retourOrder)">(nur bei Online-Zahlung)</span>',
        '@click="confirmRetour()">Retoure bestätigen</button>',
        '@click="closeRetour()">Abbrechen</button>',
    ],
    "fr": [
        '<p class="k-afhaal-status">Chargement...</p>',
        '<span class="k-empty-title">Historique</span>',
        "<span>Aucune vente cette semaine pour le moment.</span>",
        '<span class="k-hist-refunded">Retourné</span>',
        '<span class="k-afhaal-content-cap">Contenu de cette vente</span>',
        "x-text=\"'texte : “%(tekst)s”'.split('%(tekst)s').join(line.custom_text)\"",
        'order.lines.length === 0">Aucune ligne disponible.</p>',
        '@click.stop="openRetour(order)">Rembourser (retour)</button>',
        '<h3 class="k-retour-title">Retour <span x-text="retourOrder && retourOrder.order_number">',
        'for="k-retour-reden">Motif du retour</label>',
        'placeholder="p. ex. erreur de saisie"',
        '<span class="k-block-cap">Remboursement</span>',
        'x-model="retourMethode">Espèces</label>',
        'x-model="retourMethode" :disabled="!mollieAvailable(retourOrder)">Remboursement via Mollie <span class="k-hint" x-show="!mollieAvailable(retourOrder)">(uniquement pour un paiement en ligne)</span>',
        '@click="confirmRetour()">Confirmer le retour</button>',
        '@click="closeRetour()">Annuler</button>',
    ],
}

# Factuur-sheet (BO02T056).
FACTUUR = {
    "nl": [
        '<h3 class="k-retour-title">Factuur <span x-text="factuurOrder && factuurOrder.order_number">',
        'x-show="factuurInfo && factuurInfo.is_betaald">al betaald</span>',
        'x-show="factuurLaden">Gegevens laden...</p>',
        "x-text=\"'Deze bestelling heeft al factuur %(nummer)s. Hij gaat opnieuw naar %(adres)s.'.split('%(nummer)s').join(factuurInfo.invoice_number).split('%(adres)s').join(factuurInfo.invoice_email || 'het adres op de factuur')\"",
        'for="k-factuur-email">E-mail</label>',
        'for="k-factuur-naam">Naam of bedrijf</label>',
        'for="k-factuur-adres">Adres</label>',
        'placeholder="Straat en huisnummer (mag leeg)"',
        'for="k-factuur-postcode">Postcode</label>',
        'for="k-factuur-plaats">Plaats</label>',
        'x-show="factuurInfo.is_betaald">De factuur staat direct op betaald: er komt geen betaallink in.</p>',
        "x-text=\"factuurBusy ? 'Versturen...' : (heeftFactuur() ? 'Verstuur opnieuw' : 'Maak en verstuur factuur')\"",
        '@click="closeFactuur()">Annuleren</button>',
    ],
    "en": [
        '<h3 class="k-retour-title">Invoice <span x-text="factuurOrder && factuurOrder.order_number">',
        'x-show="factuurInfo && factuurInfo.is_betaald">already paid</span>',
        'x-show="factuurLaden">Loading details...</p>',
        "x-text=\"'This order already has invoice %(nummer)s. It will be sent again to %(adres)s.'.split('%(nummer)s').join(factuurInfo.invoice_number).split('%(adres)s').join(factuurInfo.invoice_email || 'the address on the invoice')\"",
        'for="k-factuur-email">Email</label>',
        'for="k-factuur-naam">Name or company</label>',
        'for="k-factuur-adres">Address</label>',
        'placeholder="Street and house number (may be empty)"',
        'for="k-factuur-postcode">Postcode</label>',
        'for="k-factuur-plaats">Town</label>',
        'x-show="factuurInfo.is_betaald">The invoice is marked as paid right away: it will not contain a payment link.</p>',
        "x-text=\"factuurBusy ? 'Sending...' : (heeftFactuur() ? 'Send again' : 'Create and send invoice')\"",
        '@click="closeFactuur()">Cancel</button>',
    ],
    "de": [
        '<h3 class="k-retour-title">Rechnung <span x-text="factuurOrder && factuurOrder.order_number">',
        'x-show="factuurInfo && factuurInfo.is_betaald">bereits bezahlt</span>',
        'x-show="factuurLaden">Daten werden geladen...</p>',
        "x-text=\"'Diese Bestellung hat bereits die Rechnung %(nummer)s. Sie wird erneut an %(adres)s gesendet.'.split('%(nummer)s').join(factuurInfo.invoice_number).split('%(adres)s').join(factuurInfo.invoice_email || 'die Adresse auf der Rechnung')\"",
        'for="k-factuur-email">E-Mail</label>',
        'for="k-factuur-naam">Name oder Firma</label>',
        'for="k-factuur-adres">Adresse</label>',
        'placeholder="Straße und Hausnummer (darf leer bleiben)"',
        'for="k-factuur-postcode">Postleitzahl</label>',
        'for="k-factuur-plaats">Ort</label>',
        'x-show="factuurInfo.is_betaald">Die Rechnung wird sofort als bezahlt markiert: Sie enthält keinen Zahlungslink.</p>',
        "x-text=\"factuurBusy ? 'Wird gesendet...' : (heeftFactuur() ? 'Erneut senden' : 'Rechnung erstellen und senden')\"",
        '@click="closeFactuur()">Abbrechen</button>',
    ],
    "fr": [
        '<h3 class="k-retour-title">Facture <span x-text="factuurOrder && factuurOrder.order_number">',
        'x-show="factuurInfo && factuurInfo.is_betaald">déjà payé</span>',
        'x-show="factuurLaden">Chargement des informations...</p>',
        "x-text=\"'Cette commande a déjà la facture %(nummer)s. Elle sera renvoyée à %(adres)s.'.split('%(nummer)s').join(factuurInfo.invoice_number).split('%(adres)s').join(factuurInfo.invoice_email || 'l’adresse figurant sur la facture')\"",
        'for="k-factuur-email">E-mail</label>',
        'for="k-factuur-naam">Nom ou entreprise</label>',
        'for="k-factuur-adres">Adresse</label>',
        'placeholder="Rue et numéro (peut rester vide)"',
        'for="k-factuur-postcode">Code postal</label>',
        'for="k-factuur-plaats">Ville</label>',
        'x-show="factuurInfo.is_betaald">La facture est directement marquée comme payée : elle ne contiendra pas de lien de paiement.</p>',
        "x-text=\"factuurBusy ? 'Envoi en cours...' : (heeftFactuur() ? 'Renvoyer' : 'Créer et envoyer la facture')\"",
        '@click="closeFactuur()">Annuler</button>',
    ],
}


@override_settings(ALLOWED_HOSTS=["*"])
class GeschiedenisLanguageTests(TaalPaginaTests):
    """Het geschiedenispaneel staat in de schil van de kassa (/), naast afhalen."""

    def geschiedenis_paneel(self, taal: str) -> str:
        html = self.pagina(taal, "/")
        begin = html.index('x-data="kassaGeschiedenis()"')
        return self.compact(html[begin : html.index("</section>", begin)])

    @staticmethod
    def compact(tekst: str) -> str:
        """Spaties rond tags weg: de opmaak van de hooks verschuift regeleinden."""
        return re.sub(r"\s*([<>])\s*", r"\1", " ".join(tekst.split()))

    def controleer_geschiedenis(self, pagina: dict[str, list[str]]) -> None:
        for taal, teksten in pagina.items():
            paneel = self.geschiedenis_paneel(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(self.compact(tekst), paneel)
                    if taal != "nl" and tekst not in pagina["nl"]:
                        for nl in pagina["nl"]:
                            if nl not in teksten:
                                self.assertNotIn(self.compact(nl), paneel)

    def test_lijst_en_retour_in_vier_talen(self) -> None:
        self.controleer_geschiedenis(LIJST_EN_RETOUR)

    def test_factuur_in_vier_talen(self) -> None:
        self.controleer_geschiedenis(FACTUUR)
