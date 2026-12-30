"""Mail "wachtwoord vergeten" voor een medewerker in zijn eigen taal (NL-4).

De hele keten van aanvraag tot bericht, zonder verzenden: de aanvraag zet de taak
klaar (`send_email_task.delay` gepatcht), `_prepare_message` bouwt het bericht zoals de
worker dat doet. De taal komt van `language_preference` van de medewerker, niet van het
verzoek.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.utils import translation

from core.models import TenantStaff
from core.services.staff_password_forgot import MAIL_TYPE, request_staff_password_link
from core.test_base import MadeFlowTestCase
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY, _prepare_message

ADRES = "sanne@example.com"

VERWACHT: dict[str, tuple[str, ...]] = {
    "nl": (
        "Nieuw wachtwoord instellen voor {b}",
        "Hoi Sanne,",
        "Er is een nieuw wachtwoord aangevraagd voor je account bij {b}. Met de knop"
        " hieronder stel je een nieuw wachtwoord in.",
        "Nieuw wachtwoord instellen: http",
        "De link werkt één uur.",
        "Heb je dit niet zelf aangevraagd, dan hoef je niets te doen. Er verandert dan niets.",
        "Je ontvangt deze e-mail omdat er een nieuw wachtwoord is aangevraagd voor het"
        " bestelsysteem van {b}.",
    ),
    "en": (
        "Set a new password for {b}",
        "Hi Sanne,",
        "A new password was requested for your account at {b}. Use the button below to set"
        " a new password.",
        "Set a new password: http",
        "The link works for one hour.",
        "If you did not request this yourself, you do not need to do anything. Nothing will"
        " change.",
        "You are receiving this email because a new password was requested for the ordering"
        " system of {b}.",
    ),
    "de": (
        "Neues Passwort für {b} festlegen",
        "Hallo Sanne,",
        "Für dein Konto bei {b} wurde ein neues Passwort angefordert. Über die Schaltfläche"
        " unten legst du ein neues Passwort fest.",
        "Neues Passwort festlegen: http",
        "Der Link ist eine Stunde gültig.",
        "Hast du das nicht selbst angefordert, brauchst du nichts zu tun. Es ändert sich dann"
        " nichts.",
        "Du erhältst diese E-Mail, weil für das Bestellsystem von {b} ein neues Passwort"
        " angefordert wurde.",
    ),
    "fr": (
        "Choisir un nouveau mot de passe pour {b}",
        "Bonjour Sanne,",
        "Un nouveau mot de passe a été demandé pour votre compte chez {b}. Le bouton"
        " ci-dessous vous permet de choisir un nouveau mot de passe.",
        "Choisir un nouveau mot de passe: http",
        "Le lien est valable une heure.",
        "Si vous n’avez pas fait cette demande vous-même, vous n’avez rien à faire. Rien ne"
        " changera.",
        "Vous recevez cet e-mail parce qu’un nouveau mot de passe a été demandé pour le"
        " système de commande de {b}.",
    ),
}


class StaffPasswordForgotLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        user = User.objects.create_user(
            username=ADRES, email=ADRES, password="OudW8woord!", first_name="Sanne"
        )
        self.member_staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )

    def bericht(self, taal: str, verzoektaal: str) -> tuple[str, str]:
        """Onderwerp en platte tekst van de mail die de worker zou versturen."""
        self.member_staff.language_preference = taal
        self.member_staff.save(update_fields=["language_preference"])
        delay = "notifications.email_queue.enqueue.send_email_task.delay"
        with (
            translation.override(verzoektaal),
            patch(delay) as taak,
            self.captureOnCommitCallbacks(execute=True),
        ):
            request_staff_password_link(tenant=self.tenant, email=ADRES)
            taak.assert_not_called()
        taak.assert_called_once()
        kwargs: dict[str, Any] = dict(taak.call_args.kwargs)
        with translation.override(verzoektaal):
            msg = _prepare_message(
                MAIL_TYPE_REGISTRY[MAIL_TYPE],
                kwargs["tenant_id"],
                kwargs["mail_type"],
                kwargs["recipient"],
                kwargs["context_ids"],
            )
        self.assertEqual(msg.to, [ADRES])
        self.assertEqual(mail.outbox, [])
        return str(msg.subject), " ".join(str(msg.body).split())

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_vier_talen_volgens_de_taal_van_de_medewerker(self) -> None:
        for taal, (onderwerp, *zinnen) in VERWACHT.items():
            with self.subTest(taal=taal):
                # Het verzoek komt bewust in een andere taal binnen.
                subject, tekst = self.bericht(taal, "de" if taal != "de" else "fr")
                self.assertEqual(subject, onderwerp.format(b=self.tenant.name))
                for zin in zinnen:
                    self.assertIn(zin.format(b=self.tenant.name), tekst)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_taal_van_het_verzoek_lekt_niet_in_de_mail(self) -> None:
        subject, tekst = self.bericht("nl", "de")
        self.assertEqual(subject, f"Nieuw wachtwoord instellen voor {self.tenant.name}")
        self.assertIn("De link werkt één uur.", tekst)
        for duits in ("Passwort", "Stunde", "Hallo"):
            self.assertNotIn(duits, subject + tekst)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_andere_taal_met_uitrol_uit_valt_terug_op_nederlands(self) -> None:
        # De wachtrij draagt nog geen taal: de aanvraag gaat door en de mail is Nederlands.
        subject, tekst = self.bericht("fr", "fr")
        self.assertEqual(subject, f"Nieuw wachtwoord instellen voor {self.tenant.name}")
        for zin in VERWACHT["nl"][1:]:
            self.assertIn(zin.format(b=self.tenant.name), tekst)
        self.assertNotIn("mot de passe", subject + tekst)
