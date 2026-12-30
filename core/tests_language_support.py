"""Supportvenster op elke backofficepagina in vier talen (BO14T001)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase

SUPPORT = {
    "nl": (
        "Snelste antwoord",
        "Stel je vraag",
        "Antwoord in je mail",
        "Antwoord binnen één werkdag, bij storingen meestal dezelfde dag.",
        'placeholder="Waar kunnen we mee helpen?"',
        "Versturen lukte niet. Probeer het nog eens, of app ons via WhatsApp.",
        ">Annuleren<",
        ">Versturen<",
        "<b>Verstuurd!</b>",
        "Je vraag is onderweg naar MadeFlow-support.",
        ">Sluiten<",
        'title="MadeFlow Support - via WhatsApp of e-mail"',
    ),
    "en": (
        "Fastest reply",
        "Ask your question",
        "Reply by email",
        "We reply within one working day, usually the same day for outages.",
        'placeholder="What can we help you with?"',
        "Sending failed. Try again, or message us on WhatsApp.",
        ">Cancel<",
        ">Send<",
        "<b>Sent!</b>",
        "Your question is on its way to MadeFlow support.",
        ">Close<",
        'title="MadeFlow Support - via WhatsApp or email"',
    ),
    "de": (
        "Schnellste Antwort",
        "Stell deine Frage",
        "Antwort per E-Mail",
        "Antwort innerhalb eines Werktags, bei Störungen meist am selben Tag.",
        'placeholder="Wobei können wir dir helfen?"',
        "Das Senden hat nicht geklappt.",
        ">Abbrechen<",
        ">Senden<",
        "<b>Gesendet!</b>",
        "Deine Frage ist unterwegs zum MadeFlow-Support.",
        ">Schließen<",
        'title="MadeFlow Support - per WhatsApp oder E-Mail"',
    ),
    "fr": (
        "Réponse la plus rapide",
        "Posez votre question",
        "Réponse par e-mail",
        "Réponse sous un jour ouvré, le plus souvent le jour même en cas de panne.",
        'placeholder="Comment pouvons-nous vous aider ?"',
        "L’envoi a échoué.",
        ">Annuler<",
        ">Envoyer<",
        "<b>Envoyé !</b>",
        "Votre question est en route vers le support MadeFlow.",
        ">Fermer<",
        'title="Assistance MadeFlow - via WhatsApp ou e-mail"',
    ),
}
ALLEEN_NL = (
    "Snelste antwoord",
    "Stel je vraag",
    "Antwoord in je mail",
    "Antwoord binnen",
    "Waar kunnen we mee helpen",
    "Versturen lukte niet",
    "Verstuurd!",
    "Je vraag is onderweg",
    "via WhatsApp of e-mail",
)


@override_settings(
    ALLOWED_HOSTS=["*"],
    PLATFORM_SUPPORT_EMAIL="support@example.com",
    PLATFORM_SUPPORT_PHONE="+31612345678",
)
class SupportVensterTaalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def _pagina(self, taal: str) -> str:
        user = User.objects.create_user(
            username=f"support_{taal}", password="testpass"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            language_preference=taal,
        )
        client = Client()
        client.force_login(user)
        response = client.get(reverse("orders:mislukte_pogingen"))
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_supportvenster_per_taal(self) -> None:
        for taal, teksten in SUPPORT.items():
            html = self._pagina(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
