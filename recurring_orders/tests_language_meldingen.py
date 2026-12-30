"""Telling, ritme, meldingen en uitzonderingen van de vaste bestellingen (BO04T079, BO04T080)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone, translation

from core.models.audit_log import ActorType
from customers.models import Customer
from payments.models import DirectDebitMandate
from recurring_orders.models import SOORT_OVERSLAAN, OrderSchedule, ScheduleRunException
from recurring_orders.tests_language_hulp import VANDAAG, HerhalingTaalTestCase
from recurring_orders.views import _pauze_te_lang_msg

TELLING = {
    "nl": ("1 actief, 1 wacht op bevestiging (3 totaal, inclusief gestopt)", "Elke 3 dagen"),
    "en": ("1 active, 1 awaiting confirmation (3 in total, including stopped)", "Every 3 days"),
    "de": (
        "1 aktiv, 1 warten auf Bestätigung (3 insgesamt, einschließlich beendeter)",
        "Alle 3 Tage",
    ),
    "fr": (
        "1 actives, 1 en attente de confirmation (3 au total, y compris arrêtées)",
        "Tous les 3 jours",
    ),
}
MELDING = {
    "nl": (
        "De bevestigmail is opnieuw verstuurd.",
        "Er is net een mail verstuurd.",
        "wacht niet meer op bevestiging",
    ),
    "en": (
        "The confirmation email has been sent again.",
        "An email was just sent.",
        "no longer awaiting confirmation",
    ),
    "de": (
        "Die Bestätigungs-E-Mail wurde erneut gesendet.",
        "Es wurde gerade eine E-Mail gesendet.",
        "wartet nicht mehr auf Bestätigung",
    ),
    "fr": (
        "L’e-mail de confirmation a été renvoyé.",
        "Un e-mail vient d’être envoyé.",
        "n’attend plus de confirmation",
    ),
}
UITZONDERING = {
    "nl": ("overgeslagen", "alleen deze keer anders"),
    "en": ("skipped", "different this time only"),
    "de": ("übersprungen", "nur dieses Mal anders"),
    "fr": ("ignorée", "différente cette fois seulement"),
}
PAUZE = {
    "nl": "De pauze-periode is te lang",
    "en": "The pause period is too long",
    "de": "Der Pausenzeitraum ist",
    "fr": "La période de pause est trop longue",
}


class MeldingenTaalTests(HerhalingTaalTestCase):
    def test_telling_en_ritme_per_taal(self) -> None:
        wachtend = self.maak_schedule(
            Customer.objects.create(tenant=self.tenant, name="Wachtklant")
        )
        OrderSchedule.objects.filter(pk=wachtend.pk).update(
            is_active=False, awaiting_confirmation=True
        )
        gestopt = self.maak_schedule(Customer.objects.create(tenant=self.tenant, name="Stopklant"))
        OrderSchedule.objects.filter(pk=gestopt.pk).update(is_active=False)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="custom_interval", interval_days=3
        )
        for taal, regels in TELLING.items():
            html = self.pagina(taal, "/herhalingen/?status=all")
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Elke 3 dagen", html)
                self.assertNotIn("inclusief gestopt", html)

    def test_mailknop_meldingen_per_taal(self) -> None:
        url = f"/api/order-schedules/{self.schedule.pk}/mandate-invite/"
        for taal, (verstuurd, te_vaak, niet_meer) in MELDING.items():
            client = self.client_voor(taal)
            with self.subTest(taal=taal, soort="geen machtiging"):
                self.assertIn(
                    niet_meer,
                    client.post(url, data={}, content_type="application/json").content.decode(),
                )
            mandate = DirectDebitMandate.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                schedule=self.schedule,
                status=DirectDebitMandate.STATUS_PENDING,
                invite_sent_at=timezone.now(),
            )
            with self.subTest(taal=taal, soort="te snel"):
                self.assertIn(
                    te_vaak,
                    client.post(url, data={}, content_type="application/json").content.decode(),
                )
            DirectDebitMandate.objects.filter(pk=mandate.pk).update(
                invite_sent_at=timezone.now() - timedelta(hours=2)
            )
            with (
                patch("recurring_orders.services.mandate.enqueue"),
                self.subTest(taal=taal, soort="verstuurd"),
            ):
                self.assertIn(
                    verstuurd,
                    client.post(url, data={}, content_type="application/json").content.decode(),
                )
            mandate.delete()

    def test_uitzonderingen_in_het_paneel_per_taal(self) -> None:
        for dagen, soort in ((10, SOORT_OVERSLAAN), (17, "afwijkend")):
            ScheduleRunException.objects.create(
                tenant=self.tenant,
                schedule=self.schedule,
                run_date=VANDAAG + timedelta(days=dagen),
                soort=soort,
                regels=[],
                created_by_actor=ActorType.CUSTOMER,
            )
        url = reverse("recurring-quickview", kwargs={"pk": self.schedule.pk})
        for taal, regels in UITZONDERING.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("overgeslagen", html)

    def test_pauzemelding_per_taal(self) -> None:
        for taal, begin in PAUZE.items():
            with translation.override(taal):
                self.assertTrue(_pauze_te_lang_msg().startswith(begin))

    def test_onbekende_extra_regel_per_taal(self) -> None:
        verwacht = {
            "nl": "Deze eenmalige regel bestaat niet (meer).",
            "en": "This one-off line no longer exists.",
            "de": "Diese einmalige Position gibt es nicht (mehr).",
            "fr": "Cette ligne ponctuelle n’existe plus.",
        }
        url = f"/api/order-schedules/{self.schedule.pk}/extra-lines/999999/"
        for taal, tekst in verwacht.items():
            antwoord = self.client_voor(taal).delete(url)
            with self.subTest(taal=taal):
                self.assertEqual(antwoord.status_code, 404)
                self.assertEqual(antwoord.json()["detail"], tekst)
