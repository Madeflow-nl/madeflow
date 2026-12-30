"""Het koppelformulier en de JSON-ingangen voor een CCV-terminal (CCV_7b)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.forms_pinterminal import CcvTerminalKoppelForm
from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, TenantPaymentSettings


class _MetLocaties(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="t_nepsleutel")
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere winkel"
        )

    def invoer(self, **afwijkend: Any) -> dict[str, Any]:
        velden: dict[str, Any] = {
            "terminal_id": "T-0001",
            "management_system_id": "MS-0001",
            "label": "Toonbank rechts",
            "location": self.location.pk,
        }
        velden.update(afwijkend)
        return velden


class CcvTerminalKoppelFormTests(_MetLocaties):
    def geldig(self, **afwijkend: Any) -> bool:
        return CcvTerminalKoppelForm(self.invoer(**afwijkend), tenant=self.tenant).is_valid()

    def test_volledige_invoer_is_geldig_met_en_zonder_ip_en_poort(self) -> None:
        self.assertTrue(self.geldig())
        self.assertTrue(self.geldig(ip="192.0.2.10", port=4100))

    def test_verplichte_velden(self) -> None:
        for veld in ("terminal_id", "management_system_id", "label", "location"):
            with self.subTest(veld=veld):
                self.assertFalse(self.geldig(**{veld: ""}))

    def test_locatie_van_een_andere_bakkerij_is_geen_geldige_keuze(self) -> None:
        self.assertFalse(self.geldig(location=self.other_location.pk))

    def test_ip_en_poort_alleen_samen_en_geldig(self) -> None:
        for ip, port in (("192.0.2.10", ""), ("", 4100), ("geen-ip", 4100), ("192.0.2.10", 70000)):
            with self.subTest(ip=ip, port=port):
                self.assertFalse(self.geldig(ip=ip, port=port))


class CcvTerminalViewTests(_MetLocaties):
    def setUp(self) -> None:
        super().setUp()
        self.koppel_url = reverse("core:ccv_terminal_koppel")

    def ontkoppel_url(self, pk: int) -> str:
        return reverse("core:ccv_terminal_ontkoppel", kwargs={"pk": pk})

    def test_eigenaar_koppelt_en_ontkoppelt_met_een_regel_in_het_activiteitenlog(self) -> None:
        resp = self.client.post(self.koppel_url, self.invoer(ip="192.0.2.10", port=4100))

        self.assertEqual(resp.status_code, 201, resp.content)
        terminal = MollieTerminal.objects.get(pk=resp.json()["id"])
        self.assertEqual((terminal.provider, terminal.tenant), ("ccv", self.tenant))

        self.assertEqual(self.client.post(self.ontkoppel_url(terminal.pk)).status_code, 200)
        self.assertFalse(MollieTerminal.objects.filter(pk=terminal.pk).exists())
        acties = set(
            ActivityLog.objects.filter(tenant=self.tenant).values_list("action", flat=True)
        )
        self.assertLessEqual({"ccv_terminal_gekoppeld", "ccv_terminal_ontkoppeld"}, acties)

    def test_dubbel_koppelen_geeft_een_nette_melding(self) -> None:
        self.client.post(self.koppel_url, self.invoer())

        resp = self.client.post(self.koppel_url, self.invoer())

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "Deze CCV-terminal is al gekoppeld.")

    def test_zonder_sleutel_wordt_koppelen_geweigerd(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="")

        resp = self.client.post(self.koppel_url, self.invoer())

        self.assertEqual(resp.status_code, 400)
        self.assertFalse(MollieTerminal.objects.exists())

    def test_kassier_en_niet_ingelogd_komen_er_niet_in(self) -> None:
        kassier = User.objects.create_user(username="kassier", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassier", password="pw")  # noqa: S106

        self.assertEqual(client.post(self.koppel_url, self.invoer()).status_code, 403)
        self.assertEqual(Client().post(self.koppel_url, self.invoer()).status_code, 302)
        self.assertFalse(MollieTerminal.objects.exists())

    def test_andere_bakkerij_kan_deze_terminal_niet_ontkoppelen(self) -> None:
        self.client.post(self.koppel_url, self.invoer())
        terminal = MollieTerminal.objects.get()

        resp = self.other_client.post(self.ontkoppel_url(terminal.pk))

        self.assertEqual(resp.status_code, 403)  # geen medewerker van deze bakkerij
        self.assertTrue(MollieTerminal.objects.filter(pk=terminal.pk).exists())

    def test_mollie_ingang_ontkoppelt_geen_ccv_terminal(self) -> None:
        """Anders was de controle op een lopende pin te omzeilen."""
        self.client.post(self.koppel_url, self.invoer())
        terminal = MollieTerminal.objects.get()

        resp = self.client.post(reverse("core:pinterminal_ontkoppel", kwargs={"pk": terminal.pk}))

        self.assertEqual(resp.status_code, 404)
        self.assertTrue(MollieTerminal.objects.filter(pk=terminal.pk).exists())

    def test_get_wordt_geweigerd(self) -> None:
        self.assertEqual(self.client.get(self.koppel_url).status_code, 405)
