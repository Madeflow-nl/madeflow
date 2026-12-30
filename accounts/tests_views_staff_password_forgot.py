"""Het aanvraagscherm "wachtwoord vergeten" voor medewerkers (NL-5a).

De service is gepatcht waar het om de view gaat (de zoekregel is getoetst in
`core/tests_services_staff_password_forgot.py`). Er gaat nergens een mail uit.
"""

from __future__ import annotations

import re
from typing import cast
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.middleware import SessionMiddleware
from django.core import mail
from django.http import HttpResponse
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.views.backoffice_password_forgot import backoffice_password_forgot
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from notifications.email_queue._renderers_staff import render_staff_password_forgot

URL = "/account/wachtwoord-vergeten/"
SERVICE = "accounts.views.backoffice_password_forgot.request_staff_password_link"
TURNSTILE = "accounts.views.backoffice_password_forgot.verify_turnstile"
VERSTUURD = "Als dit adres bij een medewerker hoort, staat er binnen een paar minuten een mail"
TE_VAAK = "Je hebt te vaak een link aangevraagd. Wacht een uur en probeer het dan opnieuw."
BEKEND = "sanne@example.com"


class StaffPasswordForgotViewTest(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.anon = Client()
        self.member = User.objects.create_user(
            username=BEKEND, email=BEKEND, password="OudW8woord!", first_name="Sanne"
        )
        self.member_staff = TenantStaff.objects.create(
            user=self.member, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )

    def _post(self, email: str, client: Client | None = None, **extra: str) -> HttpResponse:
        data = {"email": email, **extra}
        return cast(HttpResponse, (client or self.anon).post(URL, data, HTTP_HOST=self.host))

    def _tekst(self, response: HttpResponse) -> str:
        return " ".join(response.content.decode().split())

    def test_route_en_formulier_met_een_kop(self) -> None:
        self.assertEqual(reverse("backoffice-password-forgot"), URL)
        response = self.anon.get(URL, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 200)
        html = self._tekst(cast(HttpResponse, response))
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('name="email"', html)
        self.assertIn(">Stuur mij een link</button>", html)
        self.assertIn('href="/login/"', html)
        self.assertNotIn("_auth_user_id", self.anon.session)

    def test_bekend_en_onbekend_adres_geven_hetzelfde_antwoord(self) -> None:
        with patch(SERVICE) as service:
            bekend = self._post(BEKEND, client=Client())
            onbekend = self._post("niemand@example.com", client=Client())
        self.assertEqual(service.call_count, 2)
        self.assertEqual(bekend.status_code, 200)
        self.assertEqual(onbekend.status_code, bekend.status_code)
        # Byte voor byte gelijk: geen adres, geen andere opmaak, geen andere taal.
        self.assertEqual(bekend.content, onbekend.content)
        html = self._tekst(bekend)
        self.assertIn(VERSTUURD, html)
        self.assertIn("Kijk in je mail.", html)
        self.assertNotIn(BEKEND, html)
        self.assertNotIn("<form", html)

    def test_zonder_patch_ook_gelijk_en_geen_mail_binnen_het_verzoek(self) -> None:
        delay = "notifications.email_queue.enqueue.send_email_task.delay"
        with patch(delay) as taak, self.captureOnCommitCallbacks(execute=True):
            bekend = self._post(BEKEND, client=Client())
            onbekend = self._post("niemand@example.com", client=Client())
        taak.assert_called_once()
        self.assertEqual(taak.call_args.kwargs["context_ids"]["staff_id"], self.member_staff.pk)
        self.assertEqual((bekend.status_code, bekend.content), (200, onbekend.content))
        self.assertEqual(mail.outbox, [])

    def test_fout_bij_klaarzetten_verandert_het_antwoord_niet(self) -> None:
        enqueue = "notifications.email_queue.enqueue.enqueue"
        with (
            patch(enqueue, side_effect=RuntimeError("broker weg")) as mislukt,
            self.captureOnCommitCallbacks(execute=True),
        ):
            bekend = self._post(BEKEND, client=Client())
        mislukt.assert_called_once()
        with patch(enqueue) as niets, self.captureOnCommitCallbacks(execute=True):
            onbekend = self._post("niemand@example.com", client=Client())
        niets.assert_not_called()
        self.assertEqual((bekend.status_code, bekend.content), (200, onbekend.content))

    def test_service_krijgt_de_bakkerij_van_het_adres(self) -> None:
        # Medewerker van bakkerij B vraagt aan op het adres van bakkerij A: de service
        # zoekt binnen A en vindt dus niets.
        User.objects.filter(pk=self.other_user.pk).update(email="elders@example.com")
        with patch(SERVICE) as service:
            self._post("elders@example.com")
        service.assert_called_once()
        self.assertEqual(service.call_args.kwargs["tenant"], self.tenant)
        self.assertEqual(service.call_args.kwargs["email"], "elders@example.com")
        delay = "notifications.email_queue.enqueue.send_email_task.delay"
        with patch(delay) as taak, self.captureOnCommitCallbacks(execute=True):
            antwoord = self._post("elders@example.com", client=Client())
        taak.assert_not_called()
        self.assertIn(VERSTUURD, self._tekst(antwoord))

    def test_ongeldige_invoer_toont_de_fout_bij_het_veld(self) -> None:
        with patch(SERVICE) as service:
            for invoer in ("", "sanne@korenaar", "geen adres"):
                with self.subTest(invoer=invoer):
                    html = self._tekst(self._post(invoer, client=Client()))
                    self.assertIn('aria-invalid="true"', html)
                    self.assertIn('aria-describedby="id_email-melding"', html)
                    self.assertRegex(html, r'id="id_email-melding" role="alert">[^<]+</div>')
                    self.assertNotIn(VERSTUURD, html)
        service.assert_not_called()

    @override_settings(TURNSTILE_SECRET_KEY="geheim-voor-de-test")  # noqa: S106
    def test_mislukte_turnstile_roept_de_service_niet_aan(self) -> None:
        # Sleutel gezet en geen token: verify_turnstile weigert zonder Cloudflare te bellen.
        with patch(SERVICE) as service:
            response = self._post(BEKEND)
        service.assert_not_called()
        self.assertEqual(response.status_code, 403)
        html = self._tekst(response)
        self.assertIn("De beveiligingscontrole lukte niet. Probeer het nog een keer.", html)
        self.assertNotIn(VERSTUURD, html)

    def test_turnstile_krijgt_het_token_uit_het_formulier(self) -> None:
        with patch(TURNSTILE, return_value=True) as toets, patch(SERVICE) as service:
            self._post(BEKEND, turnstile_token="tok-123")  # noqa: S106
        toets.assert_called_once_with("tok-123")
        service.assert_called_once()
        with patch(TURNSTILE, return_value=False), patch(SERVICE) as geweigerd:
            self.assertEqual(self._post(BEKEND).status_code, 403)
        geweigerd.assert_not_called()

    @override_settings(TURNSTILE_SECRET_KEY="")
    def test_zonder_turnstile_sleutel_geldt_het_gedrag_van_verify_turnstile(self) -> None:
        with patch(SERVICE) as service:
            response = self._post(BEKEND)
        service.assert_called_once()
        self.assertEqual(response.status_code, 200)

    def test_zonder_bakkerij_roept_de_service_niet_aan(self) -> None:
        request = RequestFactory().post(URL, {"email": BEKEND})
        request.tenant = None  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        SessionMiddleware(lambda r: HttpResponse()).process_request(request)
        with patch(SERVICE) as service:
            response = cast(HttpResponse, backoffice_password_forgot(request))
        service.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertIn(VERSTUURD, self._tekst(response))
        self.assertNotIn("_auth_user_id", request.session)

    @override_settings(RATELIMIT_ENABLE=True)
    def test_zesde_aanvraag_binnen_het_uur_is_te_vaak(self) -> None:
        with patch(SERVICE) as service:
            for nummer in range(5):
                response = self._post(f"adres{nummer}@example.com")
                self.assertEqual(response.status_code, 200, msg=f"aanvraag {nummer + 1}")
            self.assertEqual(service.call_count, 5)
            zesde = self._post("adres5@example.com")
        self.assertEqual(service.call_count, 5)
        self.assertEqual(zesde.status_code, 429)
        html = self._tekst(zesde)
        self.assertIn(TE_VAAK, html)
        self.assertIn("Die link werkt gewoon nog.", html)
        self.assertNotIn("<form", html)
        # Het formulier bekijken mag nog wel.
        self.assertEqual(self.anon.get(URL, HTTP_HOST=self.host).status_code, 200)

    @override_settings(RATELIMIT_ENABLE=True)
    def test_een_adres_krijgt_hooguit_drie_aanvragen_per_uur_ook_van_andere_ips(self) -> None:
        def vraag(ip: str, adres: str) -> HttpResponse:
            return cast(
                HttpResponse,
                Client().post(URL, {"email": adres}, HTTP_HOST=self.host, REMOTE_ADDR=ip),
            )

        with patch(SERVICE) as service:
            for nummer in range(3):
                self.assertEqual(vraag(f"198.51.100.{nummer + 1}", BEKEND).status_code, 200)
            # Hoofdletters en een ander IP-adres omzeilen de rem niet.
            vierde = vraag("198.51.100.9", BEKEND.upper())
            self.assertEqual(service.call_count, 3)
            self.assertEqual(vierde.status_code, 429)
            # Voor een onbekend adres geldt precies dezelfde rem: geen verschil te zien.
            for nummer in range(3):
                vraag(f"198.51.100.{nummer + 20}", "niemand@example.com")
            onbekend = vraag("198.51.100.29", "niemand@example.com")
            self.assertEqual((onbekend.status_code, onbekend.content), (429, vierde.content))
            # Een ander adres vanaf weer een ander IP-adres kan gewoon.
            self.assertEqual(vraag("198.51.100.40", "ander@example.com").status_code, 200)

    def test_geen_sessie_en_geen_redirect_op_invoer(self) -> None:
        with patch(SERVICE):
            response = cast(
                HttpResponse,
                self.anon.post(
                    f"{URL}?next=https://kwaad.example/",
                    {"email": BEKEND, "next": "https://kwaad.example/"},
                    HTTP_HOST=self.host,
                ),
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Location", response.headers)
        self.assertNotIn("kwaad.example", response.content.decode())
        self.assertNotIn("_auth_user_id", self.anon.session)

    def test_kassa_host_heeft_geen_aanvraagroute(self) -> None:
        with override_settings(ROOT_URLCONF="kassa.urls"), patch(SERVICE) as service:
            self.assertEqual(self.client.get(URL).status_code, 404)
            self.assertEqual(self.client.post(URL, {"email": BEKEND}).status_code, 404)
        service.assert_not_called()


@override_settings(TOTP_ENFORCEMENT_ENABLED=True)
class StaffPasswordForgotKetenTest(TwoTenantTestCase):
    """Aanvragen, link uit de mail, nieuw wachtwoord: daarna vraagt tweestaps gewoon de code."""

    def test_na_instellen_wordt_tweestaps_gevraagd(self) -> None:
        host = f"backoffice.{self.TENANT_DOMAIN}"
        user = User.objects.create_user(username=BEKEND, email=BEKEND, password="OudW8woord!")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        TOTPDevice.objects.create(user=user, name="default", confirmed=True)
        anon = Client()
        taak = MagicMock()
        delay = "notifications.email_queue.enqueue.send_email_task.delay"
        with patch(delay, taak), self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(anon.post(URL, {"email": BEKEND}, HTTP_HOST=host).status_code, 200)
        kwargs = taak.call_args.kwargs
        _subject, html, _plain, _van = render_staff_password_forgot(
            kwargs["tenant_id"], kwargs["context_ids"]
        )
        link = re.findall(r'href="([^"]*wachtwoord-instellen/[^"]+)"', html)[0]
        pad = urlsplit(link).path
        sterk = "NieuwSterkW8woord!"
        response = anon.post(pad, {"new_password1": sterk, "new_password2": sterk}, HTTP_HOST=host)
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.check_password(sterk))
        # Binnen, maar zonder code komt hij niet verder dan de tweestaps-controle.
        vervolg = anon.get(reverse("orders:list"), HTTP_HOST=host)
        self.assertEqual(vervolg.status_code, 302)
        self.assertEqual(vervolg.headers["Location"], reverse("totp-verify"))
        # De link is eenmalig.
        self.assertEqual(Client().get(pad, HTTP_HOST=host).status_code, 400)
