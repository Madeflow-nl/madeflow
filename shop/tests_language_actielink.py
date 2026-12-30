"""Melding van de actielink (?code=X) in vier talen (tekstbatch 49T025)."""

from __future__ import annotations

import re

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

VERWACHT = {
    "nl": (
        ">Je hebt een cadeau gekregen<",
        ">Het ligt al in je mandje. Kies een ophaaldag en rond je bestelling af. Code"
        '<strong x-text="$store.promoLink.code"></strong>is al voor je ingevuld.<',
        ">Je cadeau ligt niet in je mandje<",
        ">De code blijft bewaard. Zonder cadeau gebruik je hem niet, dus je kunt hem later nog gebruiken.<",
        ">Zet het cadeau terug<",
        "'Code %(code)s is ingevuld'.split('%(code)s').join($store.promoLink.code)",
        "'Deze actie is op. Je kunt gewoon verder winkelen.' : "
        "'Deze actie is voorbij. Je kunt gewoon verder winkelen.'",
        ">Sluiten<",
    ),
    "en": (
        ">You have received a gift<",
        ">It is already in your basket. Choose a collection day and complete your order. Code"
        '<strong x-text="$store.promoLink.code"></strong>has already been entered for you.<',
        ">Put the gift back<",
        "'Code %(code)s has been entered'.split('%(code)s')",
        "'This offer has run out. You can simply carry on shopping.'",
        ">Close<",
    ),
    "de": (
        'Der Code<strong x-text="$store.promoLink.code"></strong>ist schon für dich eingetragen.<',
        ">Dein Geschenk liegt nicht in deinem Warenkorb<",
        "'Diese Aktion ist vorbei. Du kannst einfach weiter einkaufen.'",
    ),
    "fr": (
        ">Vous avez reçu un cadeau<",
        "'Le code %(code)s est saisi'.split('%(code)s')",
        "'Cette offre est épuisée. Vous pouvez continuer vos achats.'",
    ),
}


def _plat(html: str) -> str:
    """Witruimte rond tags weg (djLint-opmaak); de spatie voor <strong> zit in de bron."""
    html = re.sub(r"\s*>\s*", ">", html)
    return re.sub(r"\s*<\s*", "<", html)


class ActielinkMeldingTalenTests(SimpleTestCase):
    def test_vier_talen_nl_woordelijk(self) -> None:
        for taal, regels in VERWACHT.items():
            with translation.override(taal):
                html = _plat(render_to_string("webshop/includes/_promo_link_notice.html", {}))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_spatie_rond_de_code_blijft(self) -> None:
        with translation.override("nl"):
            html = render_to_string("webshop/includes/_promo_link_notice.html", {})
        self.assertRegex(
            html, r"af\. Code <strong x-text=\"\$store\.promoLink\.code\"></strong> is al voor"
        )
