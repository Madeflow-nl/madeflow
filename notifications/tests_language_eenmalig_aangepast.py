"""Mail "Je bestelling van ... is eenmalig aangepast" in de mailtaal (78T013)."""

from __future__ import annotations

import re
from unittest.mock import patch

from django.utils import translation

from notifications.email_queue._renderers_recurring import render_recurring_order_adjusted
from notifications.email_queue.render_language import presentatietaal
from products.models import Product
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class EenmaligAangepastLanguageTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Marieke de Vries"
        self.customer.save(update_fields=["name"])
        with patch("notifications.email_queue.enqueue.enqueue"):
            self._voeg_toe(self.croissant, 2)

    def mail(self, taal: str | None, richting: str = "erbij") -> tuple[str, str]:
        ids = {
            "order_id": self.klaar.pk,
            "schedule_id": self.schedule.pk,
            "product_id": self.croissant.pk,
            "quantity": 2,
            "richting": richting,
        }
        if taal is None:
            subject, html, _plain, _van = render_recurring_order_adjusted(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_order_adjusted(self.tenant.pk, ids)
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je bestelling van vrijdag 08 mei is eenmalig aangepast")
        for zin in (
            "2x Croissant erbij voor vrijdag 08 mei",
            "Eenmalig aangepast",
            "Hoi Marieke,",
            "Je bestelling van vrijdag 08 mei is eenmalig aangepast: 2x Croissant erbij , € 4,36"
            " extra.",
            f"Zo ziet je bestelling van vrijdag 08 mei ({self.klaar.order_number}) er nu uit:",
            "Croissant (eenmalig)",
            "Verder blijft je vaste bestelling precies zoals hij was.",
            "Iets erbij of eraf kan tot woensdag 06 mei, 18:00, via je account.",
            "Bekijk je vaste bestelling",
        ):
            self.assertIn(zin, tekst)
        _subject, tekst = self.mail(None, "eraf")
        self.assertIn("2x Croissant eraf , € 4,36 minder.", tekst)

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.mail("en")
        self.assertEqual(subject, "Your order for Friday 8 May has been changed once")
        for zin in (
            "has been changed once: 2x Croissant added , €4.36 extra.",
            "Croissant (one-off)",
            "You can add or remove something until Wednesday 6 May, 18:00, from your account.",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        _subject, tekst = self.mail("de", "eraf")
        self.assertIn("2x Croissant entfernt , 4,36 € weniger.", tekst)
        self.assertIn("Deine Bestellung vom Freitag, 8. Mai wurde einmalig geändert", tekst)
        subject, tekst = self.mail("fr")
        self.assertEqual(subject, "Votre commande du vendredi 8 mai a été modifiée une fois")
        self.assertIn("2x Croissant en plus , 4,36 € de plus.", tekst)

    def test_samengevoegde_regel_en_lekken(self) -> None:
        brood = Product.objects.get(pk=self.brood.pk)
        with patch("notifications.email_queue.enqueue.enqueue"):
            self._voeg_toe(brood, 1)
        _subject, tekst = self.mail("en")
        self.assertIn("Brood (incl. 1 one-off)", tekst)
        with translation.override("de"):
            subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je bestelling van vrijdag 08 mei is eenmalig aangepast")
        self.assertIn("Brood (waarvan 1 eenmalig)", tekst)
        self.assertNotIn("Freitag", tekst)
