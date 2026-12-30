"""Sjabloon van de herroepingsmail in de mailtaal (76T007).

Banner, foto-alt, aanhef, ontvangstzin, "Ontvangen op", doostitel, de toelichting van de
klant (letterlijk), de vervolgzin per situatie en de bewaarzin volgen de presentatietaal.
Buiten een mailrender NL, zoals vóór de batch.
"""

from __future__ import annotations

from django.utils import translation

from notifications.email_queue._renderers_herroeping import render_herroeping_ontvangen
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_herroeping_mails import HerroepingMailBasis
from orders.models import Herroeping, Retour

VAST = {
    "nl": (
        "Je herroeping is ontvangen",
        "Hoi ",
        "We hebben je herroeping van bestelling T-7 goed ontvangen. Je hoeft niets uit te "
        "leggen; hieronder staat wat er nu gebeurt.",
        "Ontvangen op",
        "Dit herroep je",
        'Je schreef erbij: "Toch niet nodig"',
        "Bewaar deze mail: hij is je bewijs van de herroeping.",
    ),
    "en": (
        "Your withdrawal has been received",
        "Hi ",
        "We have received your withdrawal from order T-7. You do not need to give a reason; "
        "below you can see what happens next.",
        "Received on",
        "What you are withdrawing from",
        'You added: "Toch niet nodig"',
        "Keep this email: it is your proof of withdrawal.",
    ),
    "de": (
        "Dein Widerruf ist eingegangen",
        "Hallo ",
        "Wir haben deinen Widerruf zu Bestellung T-7 erhalten. Du musst nichts begründen; "
        "unten steht, wie es weitergeht.",
        "Eingegangen am",
        "Das widerrufst du",
        "Du hast dazu geschrieben: „Toch niet nodig“",
        "Bewahre diese Mail auf: Sie ist dein Nachweis für den Widerruf.",
    ),
    "fr": (
        "Votre rétractation a bien été reçue",
        "Bonjour ",
        "Nous avons bien reçu votre rétractation pour la commande T-7. Vous n’avez pas à vous "
        "justifier ; voici ce qui se passe maintenant.",
        "Reçue le",
        "Ce dont vous vous rétractez",
        "Vous avez ajouté : « Toch niet nodig »",
        "Conservez cet e-mail : il constitue votre preuve de rétractation.",
    ),
}
VERVOLG = {
    "voor": {
        "nl": "We sturen niets en betalen je terug.",
        "en": "We will not send anything and will refund you.",
        "de": "Wir schicken nichts und zahlen dir das Geld zurück.",
        "fr": "Nous n’envoyons rien et vous remboursons.",
    },
    "retour": {
        "nl": "Betaal het label via de knop hieronder, dan krijg je het meteen in je mail.",
        "en": "Pay for the label using the button below and you will receive it right away",
        "de": "Bezahle das Etikett über den Button unten, dann bekommst du es sofort per Mail.",
        "fr": "Payez l’étiquette avec le bouton ci-dessous et vous la recevrez immédiatement",
    },
    "contact": {
        "nl": "We nemen contact met je op over het terugsturen.",
        "en": "We will contact you about sending it back.",
        "de": "Wir melden uns bei dir wegen der Rücksendung.",
        "fr": "Nous vous contacterons au sujet du renvoi.",
    },
}


class HerroepingsmailTaalTests(HerroepingMailBasis):
    def setUp(self) -> None:
        super().setUp()
        Herroeping.objects.filter(pk=self.h.pk).update(toelichting="Toch niet nodig")

    def _html(self, taal: str) -> str:
        # De taal van een request of medewerker mag niet doorlekken.
        with translation.override("de" if taal != "de" else "en"), presentatietaal(taal):
            _subject, html, _plain, _from = render_herroeping_ontvangen(self.tenant.pk, self._ids())
        return html

    def test_vaste_tekst_en_voor_verzending(self) -> None:
        for taal, zinnen in VAST.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)
                self.assertIn(VERVOLG["voor"][taal], html)

    def test_vervolg_bij_retour_en_contact(self) -> None:
        from products.services.verzendproduct import ensure_verzendproduct

        ensure_verzendproduct(self.tenant, "retourlabel")
        retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        Herroeping.objects.filter(pk=self.h.pk).update(voor_verzending=False, retour=retour)
        for taal, zin in VERVOLG["retour"].items():
            with self.subTest(taal=taal, situatie="retour"):
                self.assertIn(zin, self._html(taal))
        Herroeping.objects.filter(pk=self.h.pk).update(retour=None)
        for taal, zin in VERVOLG["contact"].items():
            with self.subTest(taal=taal, situatie="contact"):
                self.assertIn(zin, self._html(taal))

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            _s, html, _p, _f = render_herroeping_ontvangen(self.tenant.pk, self._ids())
        for zin in VAST["nl"]:
            self.assertIn(zin, html)

    def test_toelichting_blijft_ge_escaped(self) -> None:
        Herroeping.objects.filter(pk=self.h.pk).update(toelichting="<b>x</b>")
        html = self._html("en")
        self.assertIn('You added: "&lt;b&gt;x&lt;/b&gt;"', html)
        self.assertNotIn("<b>x</b>", html)
