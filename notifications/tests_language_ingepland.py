"""Mail "je vaste bestelling is aangemaakt" in de mailtaal (78T008)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

from accounts.models import CustomerAccount
from notifications.context.kaart_taal import datum_voluit, ritme_zin
from notifications.context.recurring_orders import build_recurring_schedule_created_context
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_guest_activation_mails import GuestMailFixture


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@dataclass(frozen=True)
class Overzicht:
    ritme_label: str
    frequency: str
    weekdagen: tuple[int, ...] = ()


class RitmeEnDatumTests(SimpleTestCase):
    def test_ritme_midden_in_een_zin_en_datum_voluit(self) -> None:
        vrijdag = Overzicht("Elke vrijdag", "weekly", (4,))
        dag = date(2030, 6, 7)
        with translation.override("de"):
            self.assertEqual(ritme_zin(vrijdag), "elke vrijdag")
            self.assertEqual(datum_voluit(dag), "vrijdag 7 juni 2030")
        for taal, ritme, datum in (
            ("en", "every Friday", "Friday 7 June 2030"),
            ("de", "jeden Freitag", "Freitag, 7. Juni 2030"),
            ("fr", "chaque vendredi", "vendredi 7 juin 2030"),
        ):
            with presentatietaal(taal):
                self.assertEqual((ritme_zin(vrijdag), datum_voluit(dag)), (ritme, datum))
        with presentatietaal("de"):
            self.assertEqual(ritme_zin(Overzicht("Maandelijks", "monthly")), "monatlich")


class IngeplandLanguageTests(GuestMailFixture):
    def setUp(self) -> None:
        super().setUp()
        schedule = self.intent.activated_schedule
        locatie = self.order.pickup_location
        assert schedule is not None and locatie is not None
        self.schedule = schedule
        locatie.name = "De <i>Lindehoeve</i>"
        locatie.save(update_fields=["name"])
        CustomerAccount.objects.create(
            user=User.objects.create_user(username=self.customer.email),
            customer=self.customer,
            tenant=self.tenant,
            invoice_frequency="monthly",
        )

    def mail(self, taal: str | None, **extra: str) -> tuple[str, str]:
        def bouw() -> tuple[str, str]:
            context = build_recurring_schedule_created_context(self.schedule)
            context.update(extra)
            html = render_to_string("emails/recurring_schedule_created.html", context)
            return str(context["subject"]), platte_tekst(html)

        if taal is None:
            return bouw()
        with presentatietaal(taal):
            return bouw()

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je vaste bestelling is aangemaakt")
        for zin in (
            "Hoi Test,",
            "Je vaste bestelling is aangemaakt. Vanaf zondag 17 mei 2026 ligt je bestelling"
            " elke zondag voor je klaar bij De &lt;i&gt;Lindehoeve&lt;/i&gt; .",
            "Je ontvangt 1x per maand een factuur.",
            "Bekijk je vaste bestelling",
            "Je ontvangt deze e-mail omdat er een vaste bestelling bij",
        ):
            self.assertIn(zin, tekst)
        _subject, tekst = self.mail(None, fulfilment_type="delivery", bezorgadres_regel="Weg 1")
        self.assertIn(
            "Vanaf zondag 17 mei 2026 bezorgen we je bestelling elke zondag op Weg 1 .", tekst
        )

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.mail("en")
        self.assertEqual(subject, "Your recurring order has been set up")
        for zin in (
            "From Sunday 17 May 2026 your order will be ready for you every Sunday at"
            " De &lt;i&gt;Lindehoeve&lt;/i&gt; .",
            "You will receive an invoice once a month.",
            "View your recurring order",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        _subject, tekst = self.mail("de")
        self.assertIn("Ab Sonntag, 17. Mai 2026 liegt deine Bestellung jeden Sonntag", tekst)
        _subject, tekst = self.mail(
            "fr", fulfilment_type="delivery", bezorgadres_regel="Rue 1", eerste_datum_tekst=""
        )
        self.assertIn(
            "Nous livrons votre commande chaque dimanche à Rue 1 . La première date de livraison"
            " n’est pas encore connue",
            tekst,
        )

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je vaste bestelling is aangemaakt")
        self.assertIn("elke zondag", tekst)
        self.assertNotIn("Sonntag", tekst)
