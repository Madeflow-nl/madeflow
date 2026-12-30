"""De JSON-ingangen voor de Pin Vandaag-sleutel in de instellingen (PV_7a)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.forms_pinterminal import PinVandaagSleutelForm
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from payments.models import TenantPaymentSettings
from payments.pinvandaag_fake import FakePinVandaag

_GOED = "pv-nepsleutel-die-pin-vandaag-aanneemt"  # noqa: S105
_TERMINAL = "PV-TERM-1"
_TRANSPORT = "payments.pinvandaag_client.requests_transport"


class PinVandaagSleutelFormTests(TwoTenantTestCase):
    def test_vorm_van_de_sleutel_en_het_terminal_id(self) -> None:
        goed = {"api_key": f"  {_GOED}  ", "terminal_id": _TERMINAL}
        self.assertTrue(PinVandaagSleutelForm(goed, tenant=self.tenant).is_valid())
        for fout in (
            {"api_key": "", "terminal_id": _TERMINAL},
            {"api_key": "twee delen", "terminal_id": _TERMINAL},
            {"api_key": "x" * 201, "terminal_id": _TERMINAL},
            {"api_key": _GOED, "terminal_id": ""},
        ):
            with self.subTest(fout=fout):
                self.assertFalse(PinVandaagSleutelForm(fout, tenant=self.tenant).is_valid())


class PinVandaagSleutelViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.opslaan = reverse("core:pinvandaag_sleutel_opslaan")
        self.verwijderen = reverse("core:pinvandaag_sleutel_verwijderen")
        patcher = patch(_TRANSPORT, FakePinVandaag(api_key=_GOED, terminals={_TERMINAL}))
        patcher.start()
        self.addCleanup(patcher.stop)

    def sleutel(self, tenant: Any = None) -> str:
        instellingen = TenantPaymentSettings.objects.filter(tenant=tenant or self.tenant).first()
        return instellingen.pinvandaag_api_key if instellingen else ""

    def test_eigenaar_slaat_een_aangenomen_sleutel_op_en_krijgt_hem_niet_terug(self) -> None:
        resp = self.client.post(self.opslaan, {"api_key": _GOED, "terminal_id": _TERMINAL})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIs(resp.json()["ok"], True)
        self.assertTrue(resp.json()["checked_at"])
        self.assertNotIn(_GOED, resp.content.decode())
        self.assertEqual(self.sleutel(), _GOED)

    def test_geweigerde_sleutel_geeft_een_nette_melding_en_slaat_niets_op(self) -> None:
        with self.assertLogs("payments", "WARNING"):
            resp = self.client.post(
                self.opslaan, {"api_key": "pv-een-typefout", "terminal_id": _TERMINAL}
            )

        self.assertEqual(resp.status_code, 400)
        self.assertIn("geweigerd", resp.json()["error"])
        self.assertNotIn("pv-een-typefout", resp.content.decode())
        self.assertEqual(self.sleutel(), "")

    def test_lege_invoer_is_een_formulierfout(self) -> None:
        resp = self.client.post(self.opslaan, {"api_key": "", "terminal_id": _TERMINAL})

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "Vul de Pin Vandaag-sleutel in.")

    def test_kassier_en_niet_ingelogd_komen_er_niet_in(self) -> None:
        kassier = User.objects.create_user(username="kassier", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassier", password="pw")  # noqa: S106
        data = {"api_key": _GOED, "terminal_id": _TERMINAL}

        for url in (self.opslaan, self.verwijderen):
            with self.subTest(url=url):
                self.assertEqual(client.post(url, data).status_code, 403)
                self.assertEqual(Client().post(url, data).status_code, 302)
        self.assertEqual(self.sleutel(), "")

    def test_eigenaar_van_de_andere_bakkerij_raakt_deze_sleutel_niet(self) -> None:
        self.other_client.post(self.opslaan, {"api_key": _GOED, "terminal_id": _TERMINAL})

        self.assertEqual(self.sleutel(), "")

    def test_get_wordt_geweigerd(self) -> None:
        self.assertEqual(self.client.get(self.opslaan).status_code, 405)

    def test_verwijderen_wist_de_sleutel(self) -> None:
        self.client.post(self.opslaan, {"api_key": _GOED, "terminal_id": _TERMINAL})

        resp = self.client.post(self.verwijderen)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.sleutel(), "")
