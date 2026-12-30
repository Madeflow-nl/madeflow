"""Kassataal en wisselen van medewerker (COMMIT_28)."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device
from kassa.services.pin_auth import set_pin

HOST = "kassa.testbakkerij.nl"
TOKEN = "tok_taal_balie_tablet"
BUSY = 'data-language-busy=".k-pay-busy, .k-qr-wait, .k-tafelpaneel-wacht"'


@override_settings(ALLOWED_HOSTS=["*"])
class KassaLanguageProfileTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "language_pack"])
        TenantRoutingMiddleware.invalidate_cache()
        self.anna = self._cashier("anna", "de", "111111")
        self.louis = self._cashier("louis", "fr", "222222")
        self.noor = self._cashier("noor", "", "333333")
        enroll_device(self.tenant, self.anna.user, TOKEN, label="Balie-tablet")
        self.device = Client()
        self.device.cookies[DEVICE_TOKEN_COOKIE] = TOKEN

    def _cashier(self, name: str, language: str, pin: str) -> TenantStaff:
        user = User.objects.create_user(username=name, password="kassa-wachtwoord-1")  # noqa: S106
        staff = TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            language_preference=language,
        )
        set_pin(staff, pin)
        return staff

    def unlock(self, pin: str) -> str:
        response = self.device.post("/pin/unlock/", {"pin": pin}, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 302)
        page = self.device.get("/", HTTP_HOST=HOST)
        self.assertEqual(page.status_code, 200)
        return " ".join(page.content.decode().split())

    def test_pin_switch_takes_the_new_cashiers_language_never_the_previous(self) -> None:
        html = self.unlock("111111")
        self.assertIn('<html lang="de">', html)
        self.assertIn('src="/static/img/flags/de.svg" alt="Deutsch"', html)
        html = self.unlock("222222")
        self.assertIn('<html lang="fr">', html)
        self.assertIn('src="/static/img/flags/fr.svg" alt="Français"', html)
        self.assertNotIn(
            'alt="Deutsch"',
            html.split('class="k-topbar k-topbar--taal"', 1)[1].split("</header>")[0],
        )
        # Zonder eigen voorkeur de bakkerijtaal, niet de taal van wie er net stond.
        html = self.unlock("333333")
        self.assertIn('<html lang="nl">', html)

    def test_guest_language_cookie_on_the_tablet_does_not_override_staff(self) -> None:
        self.device.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        self.assertIn('<html lang="fr">', self.unlock("222222"))
        self.assertIn('<html lang="nl">', self.unlock("333333"))

    def test_topbar_flag_posts_to_kassa_language_and_waits_for_payments(self) -> None:
        html = self.unlock("111111")
        topbar = html.split('class="k-topbar k-topbar--taal"', 1)[1].split("</header>")[0]
        self.assertIn('action="/taal/"', topbar)
        self.assertIn('<a class="language-flag-link" href="/taal/?next=/"', topbar)
        self.assertIn(BUSY, topbar)
        self.assertIn('<header class="k-topbar k-topbar--taal">', html)
        self.assertLess(topbar.index("language-selector"), topbar.index('class="k-cashier"'))
        self.assertIn("i18n/de.js", html.split("<script", 1)[1][:80])
        self.assertIn('id="language-feedback" role="status"', html)

    def test_save_from_kassa_writes_only_the_active_cashier(self) -> None:
        self.unlock("111111")
        response = self.device.post(
            "/taal/",
            {"language": "en", "staff_id": self.louis.pk},
            HTTP_HOST=HOST,
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.anna.refresh_from_db()
        self.louis.refresh_from_db()
        self.assertEqual(self.anna.language_preference, "en")
        self.assertEqual(self.louis.language_preference, "fr")
        self.assertEqual(self.anna.role, TenantStaff.ROLE_CASHIER)

    def test_nl_only_tenant_shows_no_flag(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        TenantRoutingMiddleware.invalidate_cache()
        html = self.unlock("111111")
        self.assertIn('<html lang="nl">', html)
        self.assertNotIn("data-language-selector", html)

    def test_reload_after_language_switch_keeps_the_session_and_new_language(self) -> None:
        self.unlock("111111")
        response = self.device.post(
            "/taal/",
            {"language": "fr", "next": "/"},
            HTTP_HOST=HOST,
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, 200)
        # De wissel herlaadt de kassa: zelfde sessie, geen pincodescherm, nu Frans.
        page = self.device.get("/", HTTP_HOST=HOST)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '<html lang="fr">')
