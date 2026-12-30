"""Bevestigpagina: betaaluitleg, akkoord en bewijs in de taal van de bezoeker (61T030).

Juridische incassobatch, besluit productowner 2026-11-18. Het bewijs (`confirmation_snapshot`) bewaart
precies de zin die de pagina toonde, met de naam van de bakkerij, de taal en de versie.
"""

from __future__ import annotations

import html as htmllib
import re
from datetime import date

from django.conf import settings
from django.test import override_settings
from django.utils import translation

from recurring_orders.services.mandate_confirm import MANDATE_PROMISE_VERSION, _build_snapshot
from shop.tests_recurring_confirm import MandateConfirmBase

UITLEG = {
    "nl": (
        "De eerste keer betaal je nu via iDEAL.",
        "Daarna betaal je 1x per maand via automatische incasso, achteraf, voor wat je hebt afgehaald.",
        "Aanpassen, toevoegen, pauzeren of stoppen kan altijd via je account.",
        "Ik geef Default toestemming om de bedragen van mijn vaste bestelling automatisch af te schrijven.",
    ),
    "en": (
        "The first time, you pay now via iDEAL.",
        "After that, you pay once a month in arrears by direct debit for what you have collected.",
        "You can always change, add to, pause or stop it from your account.",
        "I authorise Default to debit the amounts of my recurring order from my account automatically.",
    ),
    "de": (
        "Beim ersten Mal bezahlst du jetzt per iDEAL.",
        "Danach bezahlst du einmal im Monat per Lastschrift, nachträglich, für das, was du abgeholt hast.",
        "Ich ermächtige Default, die Beträge meiner wiederkehrenden Bestellung per Lastschrift von meinem Konto einzuziehen.",
    ),
    "fr": (
        "La première fois, vous payez maintenant par iDEAL.",
        "Ensuite, vous payez une fois par mois par prélèvement automatique, a posteriori, pour ce que vous avez retiré.",
        "J’autorise Default à prélever automatiquement sur mon compte les montants de ma commande récurrente.",
    ),
}
FOUT = {
    "nl": "Vink het vakje aan om je vaste bestelling te bevestigen.",
    "en": "Tick the box to confirm your recurring order.",
    "de": "Setze das Häkchen, um deine wiederkehrende Bestellung zu bestätigen.",
    "fr": "Cochez la case pour confirmer votre commande récurrente.",
}


@override_settings(ROOT_URLCONF="shop.urls")
class BevestigpaginaAkkoordTests(MandateConfirmBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def _tekst(self, taal: str, *, post: bool = False) -> str:
        self.anon.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        if post:
            response = self.anon.post(self._url(), {}, HTTP_HOST=self.TENANT_DOMAIN)
        else:
            response = self.anon.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)
        return htmllib.unescape(re.sub(r"\s+", " ", response.content.decode()))

    def _label(self, taal: str) -> str:
        match = re.search(
            r'<label for="id_akkoord" class="mandate-label"> (.*?) </label>', self._tekst(taal)
        )
        assert match is not None
        return match.group(1)

    def test_uitleg_en_akkoord_volgen_de_taal(self) -> None:
        for taal, zinnen in UITLEG.items():
            with self.subTest(taal=taal):
                html = self._tekst(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)
                if taal != "nl":
                    for nl in UITLEG["nl"]:
                        self.assertNotIn(nl, html)

    def test_fout_zonder_vinkje_in_de_taal(self) -> None:
        for taal, zin in FOUT.items():
            with self.subTest(taal=taal):
                self.assertIn(zin, self._tekst(taal, post=True))

    def test_bewijs_is_de_getoonde_zin_met_taal_en_versie(self) -> None:
        for taal in ("nl", "en", "de", "fr"):
            with self.subTest(taal=taal):
                getoond = self._label(taal)
                with translation.override(taal):
                    bewijs = _build_snapshot(self.mandate, date(2026, 5, 8))
                self.assertEqual(bewijs["belofte"], getoond)
                self.assertEqual(bewijs["belofte"], UITLEG[taal][-1])
                self.assertEqual((bewijs["taal"], bewijs["tekst_taal"]), (taal, taal))
                self.assertEqual(bewijs["belofte_versie"], MANDATE_PROMISE_VERSION)
