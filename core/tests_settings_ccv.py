"""De JSON-ingangen voor de CCV-sleutel in de instellingen (CCV_7a)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.forms_pinterminal import CcvSleutelForm
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from payments.ccv_fake import FakeCcv
from payments.models import TenantPaymentSettings

_GOED = "t_nepsleutel-die-ccv-aanneemt"  # noqa: S105
_TRANSPORT = "payments.ccv_client.requests_transport"


class CcvSleutelFormTests(TwoTenantTestCase):
    def test_vorm_van_de_sleutel(self) -> None:
        self.assertTrue(CcvSleutelForm({"api_key": f"  {_GOED}  "}, tenant=self.tenant).is_valid())
        for fout in ("", "   ", "twee delen", "x" * 201):
            with self.subTest(sleutel=fout):
                self.assertFalse(CcvSleutelForm({"api_key": fout}, tenant=self.tenant).is_valid())


class CcvSleutelViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.opslaan = reverse("core:ccv_sleutel_opslaan")
        self.verwijderen = reverse("core:ccv_sleutel_verwijderen")
        patcher = patch(_TRANSPORT, FakeCcv(_GOED))
        patcher.start()
        self.addCleanup(patcher.stop)

    def sleutel(self, tenant: Any = None) -> str:
        return TenantPaymentSettings.objects.get(tenant=tenant or self.tenant).ccv_api_key

    def test_eigenaar_slaat_een_aangenomen_sleutel_op_en_krijgt_hem_niet_terug(self) -> None:
        resp = self.client.post(self.opslaan, {"api_key": _GOED})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIs(resp.json()["ok"], True)
        self.assertTrue(resp.json()["checked_at"])
        self.assertNotIn(_GOED, resp.content.decode())
        self.assertEqual(self.sleutel(), _GOED)

    def test_geweigerde_sleutel_geeft_een_nette_melding_en_slaat_niets_op(self) -> None:
        with self.assertLogs("payments", "WARNING"):
            resp = self.client.post(self.opslaan, {"api_key": "t_een-typefout"})

        self.assertEqual(resp.status_code, 400)
        self.assertIn("geweigerd", resp.json()["error"])
        self.assertNotIn("t_een-typefout", resp.content.decode())
        self.assertEqual(self.sleutel(), "")

    def test_lege_invoer_is_een_formulierfout(self) -> None:
        resp = self.client.post(self.opslaan, {"api_key": ""})

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "Vul de CCV-sleutel in.")

    def test_kassier_en_niet_ingelogd_komen_er_niet_in(self) -> None:
        kassier = User.objects.create_user(username="kassier", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassier", password="pw")  # noqa: S106

        for url in (self.opslaan, self.verwijderen):
            with self.subTest(url=url):
                self.assertEqual(client.post(url, {"api_key": _GOED}).status_code, 403)
                self.assertEqual(Client().post(url, {"api_key": _GOED}).status_code, 302)
        self.assertEqual(self.sleutel(), "")

    def test_eigenaar_van_de_andere_bakkerij_raakt_deze_sleutel_niet(self) -> None:
        self.other_client.post(self.opslaan, {"api_key": _GOED})

        self.assertEqual(self.sleutel(), "")

    def test_get_wordt_geweigerd(self) -> None:
        self.assertEqual(self.client.get(self.opslaan).status_code, 405)

    def test_verwijderen_wist_de_sleutel(self) -> None:
        self.client.post(self.opslaan, {"api_key": _GOED})

        resp = self.client.post(self.verwijderen)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.sleutel(), "")
