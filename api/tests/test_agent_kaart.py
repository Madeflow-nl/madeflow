"""Kaart Agent-toegang op de tab Koppelingen (UI-anker in het plan, besluiten 4a en 5a)."""

from __future__ import annotations

from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from api.models import AgentToken
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

URL = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})


def _code(device: TOTPDevice) -> str:
    return str(totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)).zfill(6)


@override_settings(AGENT_API_ENABLED=True)
class AgentKaartTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.user.email = "eigenaar@voorbeeld.test"
        self.user.save()

    def _aan(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)

    def _maak(self, code: str | None = None) -> object:
        return self.client.post(
            URL,
            {
                "agent_nieuw": "1",
                "label": "Claude op laptop",
                "scopes": ["bestellingen.lezen"],
                "dagen": "30",
                "code": code or _code(self.device),
            },
        )

    def test_owner_ziet_de_kaart_met_schakelaar(self) -> None:
        resp = self.client.get(URL)
        self.assertContains(resp, "Agent-toegang (MCP)")
        self.assertContains(resp, "Agent-toegang aanzetten")

    def test_schakelaar_zet_de_tenantvlag(self) -> None:
        self.client.post(URL, {"agent_toggle": "1", "agent_aan": "1"})
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.agent_api_actief)
        self.client.post(URL, {"agent_toggle": "1"})
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.agent_api_actief)

    def test_aanmaken_zonder_juiste_2fa_code_maakt_niets(self) -> None:
        self._aan()
        self._maak(code="000000")
        self.assertEqual(AgentToken.objects.for_tenant(self.tenant).count(), 0)

    def test_aanmaken_toont_het_geheim_precies_een_keer(self) -> None:
        self._aan()
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self._maak()
        self.assertEqual(AgentToken.objects.for_tenant(self.tenant).count(), 1)
        eerste = self.client.get(URL)
        self.assertContains(eerste, "is aangemaakt")
        self.assertContains(eerste, "mfa_")
        tweede = self.client.get(URL)
        self.assertNotContains(tweede, "is aangemaakt")
        self.assertEqual(len(mail.outbox), 1)

    def test_intrekken_werkt_direct(self) -> None:
        self._aan()
        self._maak()
        token = AgentToken.objects.for_tenant(self.tenant).get()
        self.client.post(URL, {"agent_intrekken": str(token.pk)})
        token.refresh_from_db()
        self.assertIsNotNone(token.revoked_at)

    def test_medewerker_kan_de_tab_niet_gebruiken(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_EMPLOYEE)
        self._aan()
        resp = self._maak()
        self.assertIn(resp.status_code, (302, 403))  # type: ignore[attr-defined]
        self.assertEqual(AgentToken.objects.for_tenant(self.tenant).count(), 0)

    @override_settings(AGENT_API_ENABLED=False)
    def test_platform_uit_toont_melding_en_blokkeert_wijzigen(self) -> None:
        self.assertContains(self.client.get(URL), "Tijdelijk uitgeschakeld door MadeFlow")
        self.client.post(URL, {"agent_toggle": "1", "agent_aan": "1"})
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.agent_api_actief)

    def test_lijst_is_een_query(self) -> None:
        self._aan()
        for i in range(3):
            self.client.post(
                URL,
                {
                    "agent_nieuw": "1",
                    "label": f"Assistent {i}",
                    "scopes": ["bestellingen.lezen"],
                    "dagen": "30",
                    "code": _code(self.device),
                },
            )
            self.device.refresh_from_db()
            self.device.last_t = -1
            self.device.save()
        from django.test import RequestFactory

        from api.views.agent_kaart import kaart_context

        request = RequestFactory().get(URL)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.session = self.client.session
        self.tenant.refresh_from_db()
        # Sleutels, sessie laden (eenmalig geheim), de weektelling van alle sleutels samen, en de
        # instellingen (controlegetal en groet, ADR-0019), en de boekingsproducten voor een
        # websitesleutel (1 vaste query).
        with self.assertNumQueries(5):
            kaart_context(request)

    def test_formulier_zet_bij_inkoop_de_rest_uit_zonder_zichtbaar_commentaar(self) -> None:
        self._aan()
        resp = self.client.get(URL)
        self.assertContains(resp, "kiesInkoop()")
        self.assertContains(resp, 'x-model="inkoopSchrijven"')
        self.assertNotContains(resp, "{#")
