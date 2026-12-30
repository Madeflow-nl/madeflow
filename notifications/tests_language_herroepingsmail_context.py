"""Context van de herroepingsmail in de mailtaal (76T006).

Onderwerp, preheader met het ontvangstmoment, de stappen per situatie, de labelzin met prijs
en de knop volgen de presentatietaal. `ontvangen_tekst` volgt de actieve taal (ook op de
herroeppagina). Buiten een mailrender NL, zoals vóór de batch.
"""

from __future__ import annotations

from typing import Any

from django.utils import translation

from notifications.context.herroeping_mail import build_herroeping_ontvangen_context
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_herroeping_mails import HerroepingMailBasis
from orders.models import Herroeping, Retour
from orders.services.herroeping import ontvangen_tekst

MOMENT = {
    "nl": "donderdag 8 oktober 2026 om 14:32",
    "en": "Thursday 8 October 2026 at 14:32",
    "de": "Donnerstag, 8. Oktober 2026 um 14:32",  # komma en punt (76T012)
    "fr": "jeudi 8 octobre 2026 à 14:32",
}
KOP = {
    "nl": ("We hebben je herroeping ontvangen (T-7)", "Ontvangen op "),
    "en": ("We have received your withdrawal (T-7)", "Received on "),
    "de": ("Wir haben deinen Widerruf erhalten (T-7)", "Eingegangen am "),
    "fr": ("Nous avons reçu votre rétractation (T-7)", "Reçue le "),
}
STAPPEN = {
    "voor": {
        "nl": ["Besteld", "Herroepen", "Niet verstuurd", "Geld terug"],
        "en": ["Ordered", "Withdrawal", "Not shipped", "Refund"],
        "de": ["Bestellt", "Widerruf", "Nicht versandt", "Geld zurück"],
        "fr": ["Commandée", "Rétractation", "Non expédiée", "Remboursement"],
    },
    "retour": {
        "nl": ["Herroepen", "Label betalen", "Teruggestuurd", "Geld terug"],
        "en": ["Withdrawal", "Pay for label", "Sent back", "Refund"],
        "de": ["Widerruf", "Etikett bezahlen", "Zurückgeschickt", "Geld zurück"],
        "fr": ["Rétractation", "Payer l’étiquette", "Renvoyé", "Remboursement"],
    },
    "contact": {
        "nl": ["Herroepen", "Bakkerij belt", "Teruggestuurd", "Geld terug"],
        "en": ["Withdrawal", "Bakery calls", "Sent back", "Refund"],
        "de": ["Widerruf", "Bäckerei ruft an", "Zurückgeschickt", "Geld zurück"],
        "fr": ["Rétractation", "La boulangerie appelle", "Renvoyé", "Remboursement"],
    },
}
LABEL = {
    "nl": ("Stuur de producten terug met een retourlabel van € 8,95.", "Betaal je retourlabel"),
    "en": ("Send the products back with a return label for €8.95.", "Pay for your return label"),
    "de": (
        "Schick die Produkte mit einem Rücksendeetikett für 8,95 € zurück.",
        "Bezahle dein Rücksendeetikett",
    ),
    "fr": (
        "Renvoyez les produits avec une étiquette de retour à 8,95 €.",
        "Payez votre étiquette de retour",
    ),
}


class HerroepingsmailContextTaalTests(HerroepingMailBasis):
    def _context(self, taal: str) -> dict[str, Any]:
        self.h.refresh_from_db()
        # De taal van een request of medewerker mag niet doorlekken.
        with translation.override("de" if taal != "de" else "en"), presentatietaal(taal):
            return build_herroeping_ontvangen_context(self.h)

    def test_onderwerp_preheader_en_stappen_voor_verzending(self) -> None:
        for taal, (onderwerp, ontvangen) in KOP.items():
            with self.subTest(taal=taal):
                context = self._context(taal)
                self.assertEqual(context["subject"], onderwerp)
                self.assertEqual(context["preheader"], ontvangen + MOMENT[taal])
                self.assertEqual(context["ontvangen_op"], MOMENT[taal])
                namen = [stap["naam"] for stap in context["stappen"]]
                self.assertEqual(namen, STAPPEN["voor"][taal])

    def test_retour_labelzin_en_knop(self) -> None:
        from products.services.verzendproduct import ensure_verzendproduct

        ensure_verzendproduct(self.tenant, "retourlabel")
        retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        Herroeping.objects.filter(pk=self.h.pk).update(voor_verzending=False, retour=retour)
        for taal, (zin, knop) in LABEL.items():
            with self.subTest(taal=taal):
                context = self._context(taal)
                self.assertEqual(context["label_zin"], zin)
                self.assertEqual(context["cta_text"], knop)
                namen = [stap["naam"] for stap in context["stappen"]]
                self.assertEqual(namen, STAPPEN["retour"][taal])

    def test_contact_stappen(self) -> None:
        Herroeping.objects.filter(pk=self.h.pk).update(voor_verzending=False)
        for taal, namen in STAPPEN["contact"].items():
            with self.subTest(taal=taal):
                context = self._context(taal)
                self.assertEqual([stap["naam"] for stap in context["stappen"]], namen)

    def test_ontvangen_tekst_in_de_actieve_taal(self) -> None:
        for taal, moment in MOMENT.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(ontvangen_tekst(self.h), moment)

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            context = build_herroeping_ontvangen_context(self.h)
        self.assertEqual(context["subject"], KOP["nl"][0])
        self.assertEqual(context["preheader"], "Ontvangen op " + MOMENT["nl"])
