"""Mail "Je retourlabel staat klaar" in de mailtaal (76T004).

Onderwerp, knop, preheader, banner, aanhef en de drie zinnen volgen de presentatietaal;
productregels en de bijlage blijven gelijk. Buiten een mailrender NL, zoals vóór de batch.
"""

from __future__ import annotations

import shutil
import tempfile

from django.core.files.base import ContentFile
from django.test import override_settings
from django.utils import translation

from integrations.models import VervoerderKoppeling, Zending
from notifications.email_queue._renderers_retour import render_retour_label
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_retour_mails import RetourMailBasis
from orders.models import Retour

MEDIA = tempfile.mkdtemp()
VERWACHT = {
    "nl": (
        "Je retourlabel staat klaar (#T-7)",
        (
            "Print het label en plak het op de doos.",
            "Je retourlabel staat klaar",
            "Hoi ",
            "Je retourlabel voor bestelling #T-7 zit als PDF bij deze mail. "
            "Print het label en plak het op de doos.",
            "Je stuurt terug:",
            "Lever het pakket binnen 14 dagen in bij een PostNL-punt. "
            "Zodra het bij ons is, betalen we het aankoopbedrag terug.",
            "Bekijk je retour",
        ),
    ),
    "en": (
        "Your return label is ready (#T-7)",
        (
            "Print the label and stick it on the box.",
            "Your return label is ready",
            "Hi ",
            "Your return label for order #T-7 is attached to this email as a PDF. "
            "Print the label and stick it on the box.",
            "You are sending back:",
            "Drop off the parcel at a PostNL point within 14 days. "
            "As soon as it reaches us, we will refund the purchase amount.",
            "View your return",
        ),
    ),
    "de": (
        "Dein Rücksendeetikett ist bereit (#T-7)",
        (
            "Drucke das Etikett aus und klebe es auf den Karton.",
            "Dein Rücksendeetikett ist bereit",
            "Hallo ",
            "Dein Rücksendeetikett für Bestellung #T-7 hängt als PDF an dieser Mail. "
            "Drucke das Etikett aus und klebe es auf den Karton.",
            "Du schickst zurück:",
            "Gib das Paket innerhalb von 14 Tagen an einer PostNL-Stelle ab. "
            "Sobald es bei uns ist, erstatten wir den Kaufbetrag.",
            "Sieh dir deine Rücksendung an",
        ),
    ),
    "fr": (
        "Votre étiquette de retour est prête (#T-7)",
        (
            "Imprimez l’étiquette et collez-la sur le carton.",
            "Votre étiquette de retour est prête",
            "Bonjour ",
            "Votre étiquette de retour pour la commande #T-7 est jointe à cet e-mail au "
            "format PDF. Imprimez l’étiquette et collez-la sur le carton.",
            "Vous renvoyez :",
            "Déposez le colis dans un point PostNL dans les 14 jours. "
            "Dès qu’il nous parvient, nous vous remboursons le montant de l’achat.",
            "Voir votre retour",
        ),
    ),
}


@override_settings(MEDIA_ROOT=MEDIA)
class RetourlabelTaalTests(RetourMailBasis):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self) -> None:
        super().setUp()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=koppeling,
            richting="retour",
            soort="pakket",
            referentie="T-7-R",
        )
        zending.label_pdf.save("label.pdf", ContentFile(b"%PDF-1.4 nep"))
        Retour.objects.filter(pk=self.retour.pk).update(zending=zending)

    def _render(self, taal: str) -> tuple[str, str]:
        # De taal van een request of medewerker mag niet doorlekken.
        with translation.override("de" if taal != "de" else "en"), presentatietaal(taal):
            subject, html, _plain, _from, bijlage = render_retour_label(
                self.tenant.pk, {"retour_id": self.retour.pk}
            )
        self.assertEqual(bijlage[0], "retourlabel-T-7.pdf")
        return subject, html

    def test_mail_in_de_mailtaal(self) -> None:
        for taal, (onderwerp, zinnen) in VERWACHT.items():
            with self.subTest(taal=taal):
                subject, html = self._render(taal)
                self.assertEqual(subject, onderwerp)
                for zin in zinnen:
                    self.assertIn(zin, html)
                self.assertIn("2x Koffie", html)

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            subject, *_rest = render_retour_label(self.tenant.pk, {"retour_id": self.retour.pk})
        self.assertEqual(subject, "Je retourlabel staat klaar (#T-7)")
