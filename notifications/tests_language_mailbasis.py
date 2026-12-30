"""Mailbasis en mailcomponenten in de presentatietaal van de mail (tekstbatch 73T001)."""

from __future__ import annotations

import re

from django.template import TemplateSyntaxError
from django.template.loader import render_to_string
from django.utils import translation

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.context._brand import _build_brand_context
from notifications.email_queue.render_language import presentatietaal

BASIS = {
    "bakkerij_naam": "Bakkerij <Zuid>",
    "webshop_url": "https://zuid.example",
    "text_light": "#777",
    "afmeld_url": "https://zuid.example/af",
    "voorkeuren_url": "https://zuid.example/voorkeur",
}


def _plat(html: str) -> str:
    """Witruimte samenvoegen en rond tags weghalen (djLint zet tekst op eigen regels)."""
    html = re.sub(r"\s+", " ", html)
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


class MailbasisLanguageTests(MadeFlowTestCase):
    def render(
        self, taal: str | None, template: str = "emails/base_email.html", **extra: object
    ) -> str:
        context = {**_build_brand_context(self.tenant, BrandKit.load(self.tenant)), **BASIS}
        context["text_light"] = "#777"
        context.update(extra)
        if taal is None:
            return _plat(render_to_string(template, context))
        with presentatietaal(taal):
            return _plat(render_to_string(template, context))

    def test_nl_blijft_woordelijk_gelijk(self) -> None:
        html = self.render(None)
        self.assertIn('<html lang="nl"', html)
        self.assertIn(
            'omdat je een bestelling hebt geplaatst bij<a href="https://zuid.example" '
            'style="color: #777; text-decoration: underline">Bakkerij &lt;Zuid&gt;</a>.',
            html,
        )
        self.assertIn(">Afmelden</a>", html)
        self.assertIn(">E-mailvoorkeuren</a>", html)

    def test_presentatietaal_vertaalt_basis_en_lang(self) -> None:
        html = self.render("fr")
        self.assertIn('<html lang="fr"', html)
        self.assertIn("Vous recevez cet e-mail parce que vous avez passé une commande chez", html)
        self.assertIn(">Se désabonner</a>", html)
        html = self.render("de", webshop_url="")
        self.assertIn("weil du eine Bestellung bei Bakkerij &lt;Zuid&gt; aufgegeben hast.", html)
        self.assertIn(">E-Mail-Einstellungen</a>", html)

    def test_taal_van_request_lekt_niet_in_de_mail(self) -> None:
        with translation.override("en"):
            html = self.render(None)
        self.assertIn('<html lang="nl"', html)
        self.assertIn(">Afmelden</a>", html)
        self.assertNotIn("Unsubscribe", html)

    def test_componenten_volgen_de_presentatietaal(self) -> None:
        C = "emails/components/"
        context = {
            "text": "#111",
            "faq_tip": {"vraag": "V", "antwoord": "A"},
            "ondertekening": "Anna",
        }
        self.assertIn(
            "Please note:</strong>your order is only final",
            self.render("en", C + "_payment_hold_notice.html", **context),
        )
        self.assertIn("Une question fréquente", self.render("fr", C + "_faq_block.html", **context))
        prijs = self.render(
            "de", C + "_price_breakdown.html", subtotal="4,50", vat="0,37", total="4,50"
        )
        for tekst in ("Zwischensumme", "Davon MwSt.", "Summe"):
            self.assertIn(tekst, prijs)
        self.assertIn(
            "Warm wishes from the bakery,", self.render("en", C + "_verzend_groet.html", **context)
        )
        oud = self.render(None, "notifications/email/base_email.html")
        self.assertIn("Dit is een automatisch gegenereerd bericht.", oud)
        self.assertIn(
            "Ceci est un message généré automatiquement.",
            self.render("fr", "notifications/email/base_email.html"),
        )

    def test_mailtaal_neemt_geen_argumenten(self) -> None:
        from django.template import Template

        with self.assertRaises(TemplateSyntaxError):
            Template("{% load mail_taal %}{% mailtaal en %}x{% endmailtaal %}")
