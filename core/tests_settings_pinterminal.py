"""Tests voor de pinterminal-koppel-buitendeur (mollie-pinterminal COMMIT_4).

Dekt de ``PinTerminalKoppelForm`` (tenant-scoping van terminal én locatie,
fail-closed bij geen key / API-fout) en de drie JSON-views (discover/koppel/
ontkoppel): permissie (cashier 403 / anoniem 302), de happy path met
``log_activity``, en de misbruik-paden (vreemde-tenant-terminal/locatie). De
discovery-service (COMMIT_3) is gemockt; geen echte Mollie-call.
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import Client
from django.urls import reverse

from core.forms_pinterminal import PinTerminalKoppelForm
from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal
from payments.services_terminal import DiscoveredTerminal, TerminalDiscoveryError

User = get_user_model()

_FORM_DISCOVER = "core.forms_pinterminal.discover_terminals"
_VIEW_DISCOVER = "core.views_settings_pinterminal.discover_terminals"


def _terminal(terminal_id: str = "term_1") -> DiscoveredTerminal:
    return DiscoveredTerminal(
        terminal_id=terminal_id,
        label="Toonbank",
        brand="PAX",
        model="A920",
        status="active",
        mode="live",
    )


class PinTerminalKoppelFormTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere winkel"
        )

    def _form(self, **data: object) -> PinTerminalKoppelForm:
        return PinTerminalKoppelForm(data, tenant=self.tenant)

    @patch(_FORM_DISCOVER, return_value=[_terminal("term_1")])
    def test_geldige_koppeling_slaat_discovery_data_op(self, _mock: object) -> None:
        form = self._form(terminal_id="term_1", location=self.location.pk)
        self.assertTrue(form.is_valid(), form.errors)
        terminal, created = form.save()
        self.assertTrue(created)
        self.assertEqual(terminal.tenant, self.tenant)
        self.assertEqual(terminal.location, self.location)
        self.assertEqual(terminal.label, "Toonbank")
        self.assertEqual(terminal.brand, "PAX")
        self.assertEqual(terminal.model_naam, "A920")
        self.assertEqual(terminal.mode, MollieTerminal.MODE_LIVE)
        self.assertEqual(terminal.last_status, "active")
        self.assertIsNotNone(terminal.last_seen_at)

    @patch(_FORM_DISCOVER, return_value=[_terminal("term_1")])
    def test_onbekende_terminal_geweigerd(self, _mock: object) -> None:
        """Een terminal die niet op het Mollie-account staat → fout op terminal_id."""
        form = self._form(terminal_id="term_vreemd", location=self.location.pk)
        self.assertFalse(form.is_valid())
        self.assertIn("terminal_id", form.errors)

    @patch(_FORM_DISCOVER, return_value=[_terminal("term_1")])
    def test_locatie_andere_tenant_geweigerd(self, _mock: object) -> None:
        """Een locatie van een andere tenant is geen geldige keuze (tenant-scoping)."""
        form = self._form(terminal_id="term_1", location=self.other_location.pk)
        self.assertFalse(form.is_valid())
        self.assertIn("location", form.errors)

    @patch(_FORM_DISCOVER, side_effect=ImproperlyConfigured("geen key"))
    def test_geen_eigen_key_nette_fout(self, _mock: object) -> None:
        form = self._form(terminal_id="term_1", location=self.location.pk)
        self.assertFalse(form.is_valid())
        self.assertIn("sleutel", str(form.non_field_errors()).lower())

    @patch(_FORM_DISCOVER, side_effect=TerminalDiscoveryError("boom"))
    def test_api_fout_nette_fout(self, _mock: object) -> None:
        form = self._form(terminal_id="term_1", location=self.location.pk)
        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())


class PinTerminalViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.discover_url = reverse("core:pinterminal_discover")
        self.koppel_url = reverse("core:pinterminal_koppel")

    def test_discover_cashier_krijgt_403(self) -> None:
        cashier = User.objects.create_user(username="kassa", password="x")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassa", password="x")
        self.assertEqual(client.get(self.discover_url).status_code, 403)

    def test_discover_anoniem_redirect_naar_login(self) -> None:
        response = Client().get(self.discover_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    @patch(_VIEW_DISCOVER, return_value=[_terminal("term_1")])
    def test_discover_owner_krijgt_terminal_lijst(self, _mock: object) -> None:
        response = self.client.get(self.discover_url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["terminals"][0]["terminal_id"], "term_1")
        self.assertEqual(data["terminals"][0]["mode"], "live")

    @patch(_VIEW_DISCOVER, side_effect=ImproperlyConfigured("geen key"))
    def test_discover_zonder_key_geeft_400(self, _mock: object) -> None:
        response = self.client.get(self.discover_url)
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    @patch(_VIEW_DISCOVER, side_effect=TerminalDiscoveryError("boom"))
    def test_discover_api_fout_geeft_502(self, _mock: object) -> None:
        response = self.client.get(self.discover_url)
        self.assertEqual(response.status_code, 502)

    @patch(_FORM_DISCOVER, return_value=[_terminal("term_1")])
    def test_koppel_slaat_op_en_logt(self, _mock: object) -> None:
        response = self.client.post(
            self.koppel_url, {"terminal_id": "term_1", "location": self.location.pk}
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(
            MollieTerminal.objects.for_tenant(self.tenant)
            .filter(mollie_terminal_id="term_1")
            .exists()
        )
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="pinterminal_gekoppeld").exists()
        )

    @patch(_FORM_DISCOVER, return_value=[_terminal("term_1")])
    def test_koppel_vreemde_terminal_geeft_400(self, _mock: object) -> None:
        response = self.client.post(
            self.koppel_url, {"terminal_id": "term_vreemd", "location": self.location.pk}
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MollieTerminal.objects.filter(mollie_terminal_id="term_vreemd").exists())

    def test_ontkoppel_verwijdert_en_logt(self) -> None:
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_weg"
        )
        url = reverse("core:pinterminal_ontkoppel", kwargs={"pk": terminal.pk})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MollieTerminal.objects.filter(pk=terminal.pk).exists())
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="pinterminal_ontkoppeld").exists()
        )

    def test_ontkoppel_andere_tenant_geeft_404(self) -> None:
        other_location = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere")
        terminal = MollieTerminal.objects.create(
            tenant=self.other_tenant, location=other_location, mollie_terminal_id="term_ander"
        )
        url = reverse("core:pinterminal_ontkoppel", kwargs={"pk": terminal.pk})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)
        self.assertTrue(MollieTerminal.objects.filter(pk=terminal.pk).exists())


class BetalingenTabPinterminalRenderTests(TwoTenantTestCase):
    """COMMIT_5: de pinterminal-koppel-sectie rendert server-side op de betalingen-tab.

    Deterministische render-check (geen screenshot): de tab moet 200 geven, de
    gekoppelde terminal + zijn statusbadge tonen (lokale DB, geen Mollie-call), en
    de sectie blijft verborgen zonder eigen Mollie-key (fail-closed gate).
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "live_eigenkey"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})

    def test_sectie_toont_gekoppelde_terminal_uit_db(self) -> None:
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=location,
            mollie_terminal_id="term_1",
            label="Toonbank",
            last_status="active",
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Pinterminal", html)
        self.assertIn("Toonbank", html)  # label uit lokale DB
        self.assertIn("Actief", html)  # last_status == active → badge
        self.assertIn('id="pinterminal-locations"', html)  # json_script voor de JS
        self.assertIn(reverse("core:pinterminal_discover"), html)

    def test_mollie_blok_verborgen_zonder_eigen_key(self) -> None:
        """De kaart zelf blijft staan voor het CCV-blok; het Mollie-blok is fail-closed weg."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn('x-data="pinterminalCard"', html)
        self.assertNotIn(reverse("core:pinterminal_discover"), html)
        self.assertNotIn('id="pinterminal-coupled-ids"', html)
