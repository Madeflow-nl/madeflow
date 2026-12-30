"""Tests voor GoogleBusinessConfig en PickupLocation.google_location_name.

Dekt: model-creatie + __str__, tenant-isolatie via for_tenant, credential
round-trip (DB-waarde Fernet-versleuteld met enc::-prefix, get_secret ontsleutelt
terug), en de google_location_name-default.
"""

from __future__ import annotations

from core.model_fields import _ENC_PREFIX
from core.models import GoogleBusinessConfig
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation
from orders.services.accounting_credentials import get_secret, set_secret


class GoogleBusinessConfigTests(TwoTenantTestCase):
    """GoogleBusinessConfig: creatie, isolatie en credential-encryptie."""

    def test_create_and_str(self) -> None:
        config = GoogleBusinessConfig.objects.create(tenant=self.tenant)
        self.assertFalse(config.is_active)
        self.assertEqual(config.credentials, {})
        self.assertEqual(config.last_error, "")
        self.assertIsNone(config.last_sync_at)
        self.assertIn(self.tenant.name, str(config))
        self.assertIn("inactief", str(config))

        config.is_active = True
        config.save(update_fields=["is_active"])
        self.assertIn("actief", str(config))

    def test_tenant_isolation(self) -> None:
        own = GoogleBusinessConfig.objects.create(tenant=self.tenant)
        GoogleBusinessConfig.objects.create(tenant=self.other_tenant)

        own_qs = GoogleBusinessConfig.objects.for_tenant(self.tenant)
        self.assertEqual(list(own_qs), [own])

        # Tenant A ziet de config van tenant B niet.
        self.assertNotIn(
            self.other_tenant.pk,
            own_qs.values_list("tenant_id", flat=True),
        )

    def test_credential_round_trip_is_encrypted_at_rest(self) -> None:
        creds: dict[str, str] = {}
        set_secret(creds, "access_token", "geheim")
        config = GoogleBusinessConfig.objects.create(tenant=self.tenant, credentials=creds)

        # Ruwe DB-waarde: opnieuw ophalen, de opgeslagen string is enc::-geprefixt
        # (niet leesbaar als platte tekst).
        raw = GoogleBusinessConfig.objects.values_list("credentials", flat=True).get(pk=config.pk)
        stored = raw["access_token"]
        self.assertTrue(stored.startswith(_ENC_PREFIX))
        self.assertNotIn("geheim", stored)

        # get_secret ontsleutelt terug naar de oorspronkelijke waarde.
        self.assertEqual(get_secret(raw, "access_token"), "geheim")


class PickupLocationGoogleFieldTests(TwoTenantTestCase):
    """PickupLocation.google_location_name: default en zetbaarheid."""

    def test_default_is_empty(self) -> None:
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.assertEqual(loc.google_location_name, "")

    def test_can_set_value(self) -> None:
        loc = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            google_location_name="locations/123456789",
        )
        loc.refresh_from_db()
        self.assertEqual(loc.google_location_name, "locations/123456789")


class GoogleSettingsViewTests(MadeFlowTestCase):
    """Server-side render + POST van de Google-instellingen-tab (OWNER via router)."""

    URL = "/settings/google/"

    def _connect(self, locations: list[dict[str, str]] | None = None) -> GoogleBusinessConfig:
        return GoogleBusinessConfig.objects.create(
            tenant=self.tenant,
            is_active=True,
            credentials={
                "account_name": "Bakkerij Test",
                "locations": (
                    locations
                    if locations is not None
                    else [{"name": "locations/1", "title": "Bakkerij - Dorp"}]
                ),
            },
        )

    def test_not_connected_renders_connect_button(self) -> None:
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Koppel Google-bedrijfsprofiel")
        self.assertNotContains(resp, "Locaties koppelen")

    def test_connected_renders_mapping(self) -> None:
        self._connect()
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Locaties koppelen")
        self.assertContains(resp, "Bakkerij Test")
        self.assertContains(resp, f"loc_{loc.pk}")

    def test_post_valid_mapping_saves(self) -> None:
        self._connect()
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        resp = self.client.post(self.URL, {f"loc_{loc.pk}": "locations/1"})
        self.assertEqual(resp.status_code, 302)
        loc.refresh_from_db()
        self.assertEqual(loc.google_location_name, "locations/1")

    def test_post_unknown_location_not_saved(self) -> None:
        self._connect()
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.client.post(self.URL, {f"loc_{loc.pk}": "locations/999"})
        loc.refresh_from_db()
        self.assertEqual(loc.google_location_name, "")

    def test_post_disconnect_clears_tokens_and_mapping(self) -> None:
        config = self._connect()
        loc = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", google_location_name="locations/1"
        )
        resp = self.client.post(self.URL, {"disconnect": "1"})
        self.assertEqual(resp.status_code, 302)
        config.refresh_from_db()
        loc.refresh_from_db()
        self.assertFalse(config.is_active)
        self.assertEqual(config.credentials, {})
        self.assertEqual(loc.google_location_name, "")
