"""Mail "We hebben je retour ontvangen" in de mailtaal (76T005).

Onderwerp, preheader, banner, aanhef, de ontvangstzin, de geldzin per route, de PDF-zin en de
knop volgen de presentatietaal; het bedrag in de notatie van die taal. Buiten een mailrender
NL, zoals vóór de batch.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import translation

from notifications import tests_retour_mails
from notifications.email_queue._renderers_retour import render_retour_terugbetaald
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_retour_mails import RetourMailBasis
from payments.models import Payment, Refund

VERWACHT = {
    "nl": (
        "We hebben je retour ontvangen (#T-7)",
        "We maken € 8,00 binnenkort naar je over.",
        "We storten € 8,00 terug op de rekening waarmee je betaalde. "
        "Je hoeft hiervoor niets te doen.",
        (
            "We hebben je retour ontvangen.",
            "Retour ontvangen",
            "Hoi ",
            "We hebben je retour bij bestelling #T-7 ontvangen:",
            "De creditfactuur zit als PDF bij deze mail.",
            "Bekijk je retour",
        ),
    ),
    "en": (
        "We have received your return (#T-7)",
        "We will transfer €8.00 to you shortly.",
        "We will refund €8.00 to the account you paid with. You do not need to do anything.",
        (
            "We have received your return.",
            "Return received",
            "Hi ",
            "We have received your return for order #T-7:",
            "The credit note is attached to this email as a PDF.",
            "View your return",
        ),
    ),
    "de": (
        "Wir haben deine Rücksendung erhalten (#T-7)",
        "Wir überweisen dir 8,00 € in Kürze.",
        "Wir erstatten 8,00 € auf das Konto, mit dem du bezahlt hast. Du musst dafür nichts tun.",
        (
            "Wir haben deine Rücksendung erhalten.",
            "Rücksendung erhalten",
            "Hallo ",
            "Wir haben deine Rücksendung zu Bestellung #T-7 erhalten:",
            "Die Gutschrift hängt als PDF an dieser Mail.",
            "Sieh dir deine Rücksendung an",
        ),
    ),
    "fr": (
        "Nous avons reçu votre retour (#T-7)",
        "Nous vous virerons 8,00 € prochainement.",
        "Nous remboursons 8,00 € sur le compte avec lequel vous avez payé. "
        "Vous n’avez rien à faire.",
        (
            "Nous avons reçu votre retour.",
            "Retour reçu",
            "Bonjour ",
            "Nous avons reçu votre retour pour la commande #T-7 :",
            "L’avoir est joint à cet e-mail au format PDF.",
            "Voir votre retour",
        ),
    ),
}


class RetourOntvangenTaalTests(RetourMailBasis):
    def setUp(self) -> None:
        super().setUp()
        # Zelfde creditfactuur als de bestaande retourmailtests (status ontvangen).
        self.credit = tests_retour_mails.RetourMailTests._creditfactuur(self)  # type: ignore[arg-type]

    def _render(self, taal: str) -> tuple[str, str]:
        # De taal van een request of medewerker mag niet doorlekken.
        with translation.override("de" if taal != "de" else "en"), presentatietaal(taal):
            subject, html, _plain, _from, _bijlage = render_retour_terugbetaald(
                self.tenant.pk, {"retour_id": self.retour.pk}
            )
        return subject, html

    def test_overmaken_in_de_mailtaal(self) -> None:
        for taal, (onderwerp, overmaken, _storten, zinnen) in VERWACHT.items():
            with self.subTest(taal=taal):
                subject, html = self._render(taal)
                self.assertEqual(subject, onderwerp)
                self.assertIn(overmaken, html)
                for zin in zinnen:
                    self.assertIn(zin, html)
                self.assertIn("1x Koffie", html)

    def test_storten_via_mollie_in_de_mailtaal(self) -> None:
        payment = Payment.objects.create(order=self.order, amount=Decimal("16"), status="paid")
        Refund.objects.create(payment=payment, amount=Decimal("8.00"), credit_note=self.credit)
        for taal, (_onderwerp, _overmaken, storten, _zinnen) in VERWACHT.items():
            with self.subTest(taal=taal):
                _subject, html = self._render(taal)
                self.assertIn(storten, html)

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            subject, *_rest = render_retour_terugbetaald(
                self.tenant.pk, {"retour_id": self.retour.pk}
            )
        self.assertEqual(subject, "We hebben je retour ontvangen (#T-7)")
