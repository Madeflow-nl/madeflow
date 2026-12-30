"""Blokkadepagina, geen-toegang en verlopen sessie van de backoffice in vier talen (BO01T004)."""

from __future__ import annotations

from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django.utils import translation

from accounts.views.tokens import axes_lockout_response
from bakery_backoffice.views import permission_denied
from core.mixins import BackofficeLoginRequiredMixin
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase

BLOKKADE = {
    "nl": ("Probeer het over <strong>12 minuten</strong> opnieuw.", ">Terug naar inloggen</a>"),
    "en": ("Try again in <strong>12 minutes</strong>.", ">Back to log in</a>"),
    "de": ("<strong>12 Minuten</strong>", ">Zurück zur Anmeldung</a>"),
    "fr": ("<strong>12 minutes</strong>", ">Retour à la connexion</a>"),
}
SESSIE = {
    "nl": ("Je sessie is verlopen", ">Opnieuw inloggen</a>"),
    "en": (
        "Your session has expired",
        "Log in again and give it another try.",
        ">Log in again</a>",
    ),
    "de": ("Deine Sitzung ist abgelaufen", ">Erneut anmelden</a>"),
    "fr": ("Votre session a expiré", ">Se reconnecter</a>"),
}
GEEN_TOEGANG = {
    "nl": ("Geen toegang", "Je hebt geen toegang", ">Terug naar dashboard</a>"),
    "en": ("No access", ">Back to dashboard</a>"),
    "de": ("Kein Zugriff", ">Zurück zum Dashboard</a>"),
    "fr": ("Accès refusé", ">Retour au tableau de bord</a>"),
}
NIET_GEVONDEN = {
    "nl": (
        "Pagina niet gevonden",
        "Dit adres bestaat niet of is verplaatst.",
        ">Terug naar Bestellingen</a>",
    ),
    "en": (
        "Page not found",
        "This address does not exist or has been moved.",
        ">Back to Orders</a>",
    ),
    "de": (
        "Seite nicht gefunden",
        "Diese Adresse gibt es nicht oder sie wurde verschoben.",
        ">Zur\u00fcck zu Bestellungen</a>",
    ),
    "fr": (
        "Page introuvable",
        "Cette adresse n\u2019existe pas ou a \u00e9t\u00e9 d\u00e9plac\u00e9e.",
        ">Retour aux commandes</a>",
    ),
}
NIET_GEVONDEN_UITGELOGD = {
    "nl": ">Naar inloggen</a>",
    "en": ">Go to log in</a>",
    "de": ">Zur Anmeldung</a>",
    "fr": ">Aller \u00e0 la connexion</a>",
}

GEEN_TOEGANG_BAKKERIJ = {
    "nl": "Je hebt geen toegang tot deze bakkerij.",
    "en": "You don\u2019t have access to this bakery.",
    "de": "Du hast keinen Zugriff auf diese B\u00e4ckerei.",
    "fr": "Vous n\u2019avez pas acc\u00e8s \u00e0 cette boulangerie.",
}
DEMO_KOPPELING = {
    "nl": "Koppelingen zijn niet beschikbaar in de demo.",
    "en": "Connections are not available in the demo.",
    "de": "Verkn\u00fcpfungen sind in der Demo nicht verf\u00fcgbar.",
    "fr": "Les connexions ne sont pas disponibles dans la d\u00e9mo.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class BlokkadeEn403LanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"

    def _client(self, language: str, enforce_csrf_checks: bool = False) -> Client:
        client = Client(enforce_csrf_checks=enforce_csrf_checks)
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        return client

    def _check(self, html: str, taal: str, regels: tuple[str, ...], nl: tuple[str, ...]) -> None:
        html = " ".join(html.split())
        for regel in regels:
            with self.subTest(taal=taal, regel=regel):
                self.assertIn(regel, html)
        if taal != "nl":
            for tekst in nl:
                self.assertNotIn(tekst, html)

    @patch("accounts.views.tokens._axes_cooloff_minutes_remaining", return_value=12)
    def test_blokkadepagina(self, _mock: object) -> None:
        for taal, regels in BLOKKADE.items():
            request = RequestFactory().get("/login/")
            request.user = AnonymousUser()
            request.LANGUAGE_CODE = taal
            with translation.override(taal):
                response = axes_lockout_response(request)
            self.assertEqual(response.status_code, 429)
            html = response.content.decode()
            self.assertIn(f'<html lang="{taal}">', html)
            self._check(html, taal, regels, ("Tijdelijk geblokkeerd", "Terug naar inloggen"))

    def test_verlopen_sessie(self) -> None:
        for taal, regels in SESSIE.items():
            response = self._client(taal, enforce_csrf_checks=True).post(
                "/login/", {"username": "x", "password": "y"}, HTTP_HOST=self.host
            )
            self.assertEqual(response.status_code, 403)
            self._check(response.content.decode(), taal, regels, ("Je sessie is verlopen",))

    def test_geen_toegang(self) -> None:
        # Een ingelogde medewerker krijgt zijn eigen taalvoorkeur, niet de taalcookie.
        for taal, regels in GEEN_TOEGANG.items():
            user = User.objects.create_user(
                username=f"bakker_{taal}", password="testpass"
            )  # noqa: S106
            TenantStaff.objects.create(
                user=user,
                tenant=self.tenant,
                role=TenantStaff.ROLE_BAKER,
                language_preference=taal,
            )
            client = Client()
            client.force_login(user)
            response = client.get(reverse("core:settings"))
            self.assertEqual(response.status_code, 403)
            self._check(response.content.decode(), taal, regels, ("Geen toegang", "Terug naar"))

    def test_pagina_niet_gevonden(self) -> None:
        # Ingelogd: de taalvoorkeur van de medewerker. Niet ingelogd: de taalcookie.
        for taal, regels in NIET_GEVONDEN.items():
            user = User.objects.create_user(
                username=f"zoekt_{taal}", password="testpass"
            )  # noqa: S106
            TenantStaff.objects.create(
                user=user,
                tenant=self.tenant,
                role=TenantStaff.ROLE_BAKER,
                language_preference=taal,
            )
            client = Client()
            client.force_login(user)
            response = client.get("/bestaat-niet/", HTTP_HOST=self.host)
            self.assertEqual(response.status_code, 404)
            nl = ("Pagina niet gevonden", "Dit adres bestaat", "Terug naar")
            self._check(response.content.decode(), taal, regels, nl)

            response = self._client(taal).get("/bestaat-niet/", HTTP_HOST=self.host)
            self.assertEqual(response.status_code, 404)
            html = response.content.decode()
            self.assertIn(f'<html lang="{taal}">', html)
            uitgelogd = (*regels[:2], NIET_GEVONDEN_UITGELOGD[taal])
            self._check(html, taal, uitgelogd, ("Pagina niet gevonden", "Naar inloggen"))

    def test_melding_zonder_toegang_tot_bakkerij(self) -> None:
        # Ingelogd, maar geen medewerker van deze bakkerij: de melding volgt de actieve taal.
        user = User.objects.create_user(username="vreemde", password="testpass")  # noqa: S106
        for taal, zin in GEEN_TOEGANG_BAKKERIJ.items():
            request = RequestFactory().get("/")
            request.user = user
            request.tenant = self.tenant  # type: ignore[attr-defined]
            with self.subTest(taal=taal), translation.override(taal):
                with self.assertRaises(PermissionDenied) as ctx:
                    BackofficeLoginRequiredMixin().dispatch(request)
                self.assertEqual(str(ctx.exception), zin)

    def test_melding_koppeling_in_demo(self) -> None:
        from core.services.oauth_state import ensure_oauth_allowed

        self.tenant.is_demo = True
        for taal, zin in DEMO_KOPPELING.items():
            with self.subTest(taal=taal), translation.override(taal):
                with self.assertRaises(PermissionDenied) as ctx:
                    ensure_oauth_allowed(self.tenant)
                self.assertEqual(str(ctx.exception), zin)

    def test_standaardtekst_zonder_eigen_melding(self) -> None:
        # PermissionDenied zonder bericht: de standaardtekst volgt de taal van het verzoek.
        zinnen = {
            "nl": "Je hebt geen toegang tot deze pagina.",
            "en": "You don\u2019t have access to this page.",
            "de": "Du hast keinen Zugriff auf diese Seite.",
            "fr": "Vous n\u2019avez pas acc\u00e8s \u00e0 cette page.",
        }
        for taal, zin in zinnen.items():
            user = User.objects.create_user(
                username=f"zonder_melding_{taal}", password="testpass"
            )  # noqa: S106
            TenantStaff.objects.create(
                user=user,
                tenant=self.tenant,
                role=TenantStaff.ROLE_BAKER,
                language_preference=taal,
            )
            request = RequestFactory().get("/")
            request.user = user
            request.tenant = self.tenant  # type: ignore[attr-defined]
            request.LANGUAGE_CODE = taal
            with self.subTest(taal=taal), translation.override(taal):
                response = permission_denied(request, PermissionDenied())
                self.assertEqual(response.status_code, 403)
                html = " ".join(response.content.decode().split())
                self.assertIn(zin, html)
                if taal != "nl":
                    self.assertNotIn("Je hebt geen toegang", html)
