"""Incassoblok van de checkout in vier talen (juridische tekstbatch 49T042, besluit productowner 2026-11-18).

De zes blokken over een vaste bestelling (gast, nieuwe machtiging, machtiging nog niet bevestigd,
bestaande machtiging, niets te betalen, op rekening) en de melding zonder geschikte betaalwijze.
De server rendert alle blokken; Alpine kiest er één. NL blijft woordelijk gelijk.
"""

from __future__ import annotations

from shop.tests_language_checkout_betaalblok import _BetaalblokBasis

LEAD = '<p class="checkout-pay-context-lead">%s</p>'

ZINNEN = {
    "nl": (
        "Je stelt een vaste bestelling in.",
        "Doe je dat niet binnen 3 dagen, dan start hij niet en wordt er niets afgeschreven.",
        "Daarmee geef je ons toestemming om voortaan maandelijks via automatische incasso van je rekening af te schrijven.",
        "Je vaste bestelling start zodra je de machtiging bevestigt via de mail die je van ons kreeg.",
        "1x per maand krijg je een overzicht en twee dagen later wordt dat bedrag automatisch afgeschreven.",
        "Je hoeft niets te betalen. Je vaste bestelling start meteen.",
        "De volgende bestellingen komen gewoon op je rekening.",
        "Kies eenmalig, of neem contact op met de bakkerij.",
    ),
    "en": (
        "You are setting up a recurring order.",
        "If you do not do so within 3 days, it will not start and nothing will be debited.",
        "By doing so, you authorise us to debit your account monthly by direct debit from now on.",
        "Your recurring order starts as soon as you confirm the direct debit mandate via the email we sent you.",
        "once a month you receive a statement, and two days later that amount is debited automatically.",
        "You don’t need to pay anything. Your recurring order starts right away.",
        "Your next orders will simply be put on account.",
        "Choose a one-off order, or contact the bakery.",
    ),
    "de": (
        "Du richtest eine wiederkehrende Bestellung ein.",
        "Tust du das nicht innerhalb von 3 Tagen, startet sie nicht und es wird nichts abgebucht.",
        "Damit ermächtigst du uns, künftig monatlich per SEPA-Lastschrift von deinem Konto abzubuchen.",
        "sobald du das Lastschriftmandat über die E-Mail bestätigst, die du von uns bekommen hast.",
        "Einmal im Monat bekommst du eine Übersicht, und zwei Tage später wird dieser Betrag automatisch abgebucht.",
        "Du musst nichts bezahlen. Deine wiederkehrende Bestellung startet sofort.",
        "Die nächsten Bestellungen kommen einfach auf deine Rechnung.",
        "Wähle eine einmalige Bestellung oder wende dich an die Bäckerei.",
    ),
    "fr": (
        "Vous mettez en place une commande récurrente.",
        "Si vous ne confirmez pas dans les 3 jours, elle ne démarre pas et rien n’est prélevé.",
        "Vous nous autorisez ainsi à prélever désormais chaque mois le montant dû sur votre compte par prélèvement automatique.",
        "Votre commande récurrente démarre dès que vous confirmez le mandat de prélèvement via l’e-mail que nous vous avons envoyé.",
        "une fois par mois, vous recevez un relevé, et le montant est prélevé automatiquement deux jours plus tard.",
        "Vous n’avez rien à payer. Votre commande récurrente démarre immédiatement.",
        "Les commandes suivantes seront simplement réglées sur facture.",
        "Choisissez une commande unique ou contactez la boulangerie.",
    ),
}


class CheckoutIncassoblokLanguageTests(_BetaalblokBasis):
    def test_incassoblok_volgt_de_taal(self) -> None:
        for language, zinnen in ZINNEN.items():
            with self.subTest(language=language):
                html = self.html(language)
                self.assertEqual(html.count(LEAD % zinnen[0]), 6)
                for zin in zinnen[1:]:
                    self.assertIn(zin, html)
                if language != "nl":
                    for nl in ZINNEN["nl"]:
                        self.assertNotIn(nl, html)

    def test_nl_woordelijk_gelijk(self) -> None:
        html = self.html("nl")
        for zin in (
            "Deze eerste bestelling betaal je nu met iDEAL. Daarna krijg je een mail: pas als je daarin bevestigt, start je vaste bestelling. Doe je dat niet binnen 3 dagen, dan start hij niet en wordt er niets afgeschreven.",
            "Deze eerste bestelling betaal je nu met iDEAL. Daarmee geef je ons toestemming om voortaan maandelijks via automatische incasso van je rekening af te schrijven. Aanpassen, pauzeren of stopzetten kan altijd via je account.",
            "Deze bestelling betaal je nu. Daarna loopt je vaste bestelling via je bestaande machtiging: 1x per maand krijg je een overzicht en twee dagen later wordt dat bedrag automatisch afgeschreven. Aanpassen, pauzeren of stopzetten kan altijd via je account.",
            "Een vaste bestelling met automatische incasso kun je niet bij het afhalen of met bitcoin betalen, en online betalen kan hier niet. Kies eenmalig, of neem contact op met de bakkerij.",
        ):
            self.assertIn(zin, html)
