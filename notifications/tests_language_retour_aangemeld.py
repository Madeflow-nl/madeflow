"""Mail "Je retour is aangemeld" in de mailtaal (76T003).

Onderwerp, knop, preheader, banner, aanhef, zinnen en labelprijs volgen de presentatietaal;
productregels blijven letterlijk. Buiten een mailrender NL, zoals vóór de batch.
"""

from __future__ import annotations

from django.utils import translation

from notifications.email_queue._renderers_retour import render_retour_aangemeld
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_retour_mails import RetourMailBasis
from orders.models import Retour, RetourStatus

TE_BETALEN = {
    "nl": (
        "Je retour is aangemeld (#T-7)",
        (
            "Betaal het retourlabel, dan sturen we het meteen.",
            "Je retour is aangemeld",
            "Hoi ",
            "Je retour bij bestelling #T-7 is aangemeld. Je stuurt terug:",
            "Betaal het retourlabel van € 8,95, dan krijg je het meteen in je mail. "
            "Je krijgt het aankoopbedrag terug zodra je pakket bij ons is.",
            "Betaal je retourlabel",
        ),
    ),
    "en": (
        "Your return has been registered (#T-7)",
        (
            "Pay for the return label and we will send it right away.",
            "Your return has been registered",
            "Hi ",
            "Your return for order #T-7 has been registered. You are sending back:",
            "Pay for the return label of €8.95 and you will receive it right away by email. "
            "You get the purchase amount back as soon as your parcel reaches us.",
            "Pay for your return label",
        ),
    ),
    "de": (
        "Deine Rücksendung ist angemeldet (#T-7)",
        (
            "Bezahle das Rücksendeetikett, dann schicken wir es sofort.",
            "Deine Rücksendung ist angemeldet",
            "Hallo ",
            "Deine Rücksendung zu Bestellung #T-7 ist angemeldet. Du schickst zurück:",
            "Bezahle das Rücksendeetikett für 8,95 €, dann bekommst du es sofort per Mail. "
            "Den Kaufbetrag bekommst du zurück, sobald dein Paket bei uns ist.",
            "Bezahle dein Rücksendeetikett",
        ),
    ),
    "fr": (
        "Votre retour est déclaré (#T-7)",
        (
            "Payez l’étiquette de retour et nous vous l’envoyons tout de suite.",
            "Votre retour est déclaré",
            "Bonjour ",
            "Votre retour pour la commande #T-7 est déclaré. Vous renvoyez :",
            "Payez l’étiquette de retour de 8,95 € et vous la recevrez immédiatement par "
            "e-mail. Vous êtes remboursé du montant de l’achat dès que votre colis nous parvient.",
            "Payez votre étiquette de retour",
        ),
    ),
}
GRATIS = {
    "nl": ("Je retourlabel komt eraan.", "Deze retour is gratis.", "Bekijk je retour"),
    "en": ("Your return label is on its way.", "This return is free.", "View your return"),
    "de": (
        "Dein Rücksendeetikett ist unterwegs.",
        "Diese Rücksendung ist kostenlos.",
        "Sieh dir deine Rücksendung an",
    ),
    "fr": ("Votre étiquette de retour arrive.", "Ce retour est gratuit.", "Voir votre retour"),
}


class RetourAangemeldTaalTests(RetourMailBasis):
    def setUp(self) -> None:
        super().setUp()
        from products.services.verzendproduct import ensure_verzendproduct

        ensure_verzendproduct(self.tenant, "retourlabel")

    def _render(self, taal: str) -> tuple[str, str]:
        # De taal van een request of medewerker mag niet doorlekken.
        with translation.override("de" if taal != "de" else "en"), presentatietaal(taal):
            subject, html, _plain, _from = render_retour_aangemeld(
                self.tenant.pk, {"retour_id": self.retour.pk}
            )
        return subject, html

    def test_te_betalen_in_de_mailtaal(self) -> None:
        for taal, (onderwerp, zinnen) in TE_BETALEN.items():
            with self.subTest(taal=taal):
                subject, html = self._render(taal)
                self.assertEqual(subject, onderwerp)
                for zin in zinnen:
                    self.assertIn(zin, html)
                self.assertIn("2x Koffie", html)

    def test_gratis_in_de_mailtaal(self) -> None:
        Retour.objects.filter(pk=self.retour.pk).update(gratis=True, status=RetourStatus.BETAALD)
        for taal, zinnen in GRATIS.items():
            with self.subTest(taal=taal):
                _subject, html = self._render(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            subject, _html, _p, _f = render_retour_aangemeld(
                self.tenant.pk, {"retour_id": self.retour.pk}
            )
        self.assertEqual(subject, "Je retour is aangemeld (#T-7)")
