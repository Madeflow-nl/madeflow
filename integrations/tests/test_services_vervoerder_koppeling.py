"""Koppelen, testen, loskoppelen: fail-closed, gelogd zonder key, tenant-gescoped (COMMIT_17)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.urls import reverse

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling
from integrations.services.vervoerder_koppeling import (
    actieve_koppeling,
    koppel_vervoerder,
    log_vervoerder,
    ontkoppel_vervoerder,
    test_vervoerder,
)
from integrations.vervoerders.base import VervoerderFout

URL = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})
CONTROLE = "integrations.vervoerders.nep.NepAdapter.controleer_verbinding"


class KoppelingServiceTests(TwoTenantTestCase):
    def test_koppelen_en_token(self) -> None:
        koppeling = koppel_vervoerder(
            tenant=self.tenant, provider="nep", api_key="k1", actor=self.user
        )
        token = koppeling.webhook_token
        self.assertTrue(koppeling.is_active)
        self.assertIsNotNone(koppeling.laatst_getest_at)
        koppel_vervoerder(tenant=self.tenant, provider="nep", api_key="k2", actor=self.user)
        koppeling.refresh_from_db()
        self.assertEqual(koppeling.api_key, "k2")
        self.assertEqual(koppeling.webhook_token, token)
        self.assertEqual(VervoerderKoppeling.objects.filter(tenant=self.tenant).count(), 1)

    def test_afgewezen_key_slaat_niets_op(self) -> None:
        with patch(CONTROLE, side_effect=VervoerderFout("Sleutel klopt niet.")):
            with self.assertRaisesMessage(VervoerderFout, "Sleutel klopt niet."):
                koppel_vervoerder(
                    tenant=self.tenant, provider="nep", api_key="fout", actor=self.user
                )
        self.assertFalse(VervoerderKoppeling.objects.filter(tenant=self.tenant).exists())

    def test_lege_key_in_service_geweigerd(self) -> None:
        with self.assertRaises(VervoerderFout):
            koppel_vervoerder(tenant=self.tenant, provider="nep", api_key="  ", actor=self.user)

    def test_testen_zet_tijd_of_fout(self) -> None:
        self.assertEqual(
            test_vervoerder(tenant=self.tenant, actor=self.user),
            "Er is nog geen vervoerder gekoppeld.",
        )
        koppel_vervoerder(tenant=self.tenant, provider="nep", api_key="k", actor=self.user)
        self.assertIsNone(test_vervoerder(tenant=self.tenant, actor=self.user))
        with patch(CONTROLE, side_effect=VervoerderFout("Sleutel verlopen.")):
            self.assertEqual(
                test_vervoerder(tenant=self.tenant, actor=self.user), "Sleutel verlopen."
            )
        koppeling = actieve_koppeling(self.tenant)
        assert koppeling is not None
        self.assertEqual(koppeling.laatste_fout, "Sleutel verlopen.")

    def test_ontkoppelen_laat_rij_staan(self) -> None:
        koppel_vervoerder(tenant=self.tenant, provider="nep", api_key="k", actor=self.user)
        ontkoppel_vervoerder(tenant=self.tenant, actor=self.user)
        koppeling = VervoerderKoppeling.objects.get(tenant=self.tenant)
        self.assertFalse(koppeling.is_active)
        self.assertEqual(koppeling.api_key, "")

    def test_log_zonder_key(self) -> None:
        koppel_vervoerder(
            tenant=self.tenant, provider="nep", api_key="supergeheim", actor=self.user
        )
        test_vervoerder(tenant=self.tenant, actor=self.user)
        ontkoppel_vervoerder(tenant=self.tenant, actor=self.user)
        acties = list(
            ActivityLog.objects.filter(tenant=self.tenant, target_type="vervoerder_koppeling")
            .order_by("pk")
            .values_list("action", "changes")
        )
        self.assertEqual(
            [a for a, _c in acties],
            ["vervoerder_gekoppeld", "vervoerder_getest", "vervoerder_ontkoppeld"],
        )
        self.assertNotIn("supergeheim", str(acties))

    def test_log_vervoerder_schrijft_een_regel(self) -> None:
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        log_vervoerder(self.tenant, self.user, "vervoerder_getest", koppeling, None, gelukt=True)
        log = ActivityLog.objects.get(tenant=self.tenant, action="vervoerder_getest")
        self.assertEqual(log.changes, {"gelukt": True})
        self.assertEqual(log.target_id, koppeling.pk)

    def test_tenant_isolatie(self) -> None:
        koppel_vervoerder(
            tenant=self.other_tenant, provider="nep", api_key="b", actor=self.other_user
        )
        ontkoppel_vervoerder(tenant=self.tenant, actor=self.user)
        self.assertIsNotNone(actieve_koppeling(self.other_tenant))
        self.assertIsNone(actieve_koppeling(self.tenant))


class KoppelingViewTests(TwoTenantTestCase):
    def _post(self, data: dict[str, str]) -> Any:
        return self.client.post(URL, data, follow=True)

    def test_kaart_zonder_key_in_html(self) -> None:
        self._post({"provider": "nep", "api_key": "zichtbaar-niet"})
        response = self.client.get(URL)
        self.assertContains(response, "Gekoppeld")
        self.assertNotContains(response, "zichtbaar-niet")
        koppeling = actieve_koppeling(self.tenant)
        assert koppeling is not None
        self.assertNotContains(response, koppeling.webhook_token)

    def test_test_en_ontkoppel_via_tab(self) -> None:
        self._post({"provider": "nep", "api_key": "k"})
        with patch(CONTROLE, side_effect=VervoerderFout("Sleutel verlopen.")):
            response = self._post({"vervoerder_test": "1"})
        self.assertContains(response, "Sleutel verlopen.")
        self._post({"vervoerder_ontkoppel": "1"})
        self.assertIsNone(actieve_koppeling(self.tenant))

    def test_niet_owner_geweigerd(self) -> None:
        from django.contrib.auth.models import User

        from core.models import TenantStaff

        bakker = User.objects.create_user(username="bakker", password="x")
        TenantStaff.objects.create(user=bakker, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        self.client.force_login(bakker)
        self.client.post(URL, {"provider": "nep", "api_key": "k"})
        self.assertIsNone(actieve_koppeling(self.tenant))
