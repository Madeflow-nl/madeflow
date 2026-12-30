"""De kaart Uitstraling in de tab Kassa (PLAN_KEUZELIJSTEN COMMIT_21, eigenaar-gated)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import override_settings

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings

URL = "/settings/kassa/"


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class UitstralingTabTests(MadeFlowTestCase):
    def test_tab_toont_de_kaart(self) -> None:
        html = self.client.get(URL).content.decode()

        self.assertIn('name="kleurset"', html)
        self.assertIn('name="tegels"', html)

    def test_eigenaar_slaat_op(self) -> None:
        resp = self.client.post(
            URL, {"action": "uitstraling", "kleurset": "zee", "tegels": "tekst"}
        )

        self.assertEqual(resp.status_code, 302)
        inst = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual((inst.kleurset, inst.logo_tonen, inst.tegels), ("zee", False, "tekst"))

    def test_vrije_kleur_verandert_niets(self) -> None:
        self.client.post(URL, {"action": "uitstraling", "kleurset": "#000", "tegels": "foto"})

        inst, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)
        self.assertEqual(inst.kleurset, "huisstijl")

    def test_uitstraling_raakt_de_vergrendelinstellingen_niet(self) -> None:
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"auto_lock_after_minutes": 10}
        )
        self.client.post(URL, {"action": "uitstraling", "kleurset": "kers", "tegels": "foto"})

        self.assertEqual(KassaSettings.objects.get(tenant=self.tenant).auto_lock_after_minutes, 10)

    def test_kassier_mag_niet_wijzigen(self) -> None:
        kassier = User.objects.create_user(username="kassier_k5a", password="pw")
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client.logout()
        self.client.login(username="kassier_k5a", password="pw")

        resp = self.client.post(
            URL, {"action": "uitstraling", "kleurset": "kers", "tegels": "tekst"}
        )

        self.assertIn(resp.status_code, (403, 302))
        inst, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)
        self.assertEqual(inst.kleurset, "huisstijl")
