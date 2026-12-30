"""Koppelen met SnelStart via de activatielink en de webhook (certificering)."""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.test import override_settings

from core.exceptions import AccountingSyncError
from core.models.activity import ActivityLog
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services import snelstart_coupling as sc
from orders.services.accounting_credentials import get_secret

_META = {
    "administrations": [{"id": "adm-1", "naam": "Proef"}],
    "tax_rates": [{"btwSoort": "Laag", "btwPercentage": 9.0}],
    "ledger_accounts": [{"id": "g1", "nummer": "8010"}],
}
_FETCH = "orders.services.accounting_snelstart_setup.fetch_metadata"


@override_settings(SNELSTART_PRIMARY_KEY="pk-platform", SNELSTART_APP_SHORTNAME="madeflowtest")
class CouplingBase(MadeFlowTestCase):
    def _reference(self) -> str:
        url = sc.activation_url(
            self.tenant, "https://bakkerij.example/settings/boekhouding/", scopes_akkoord=True
        )
        query = parse_qs(urlparse(url).query)
        self.assertTrue(url.startswith("https://web.snelstart.nl/couplings/activate/madeflowtest?"))
        self.assertEqual(query["successUrl"], ["https://bakkerij.example/settings/boekhouding/"])
        reference = query["referenceKey"][0]
        self.assertLessEqual(len(reference), 500)
        return reference

    def _config(self) -> AccountingConfig:
        return AccountingConfig.objects.get(tenant=self.tenant)


class ActivationTests(CouplingBase):
    def test_link_carries_a_code_for_this_bakery(self) -> None:
        reference = self._reference()
        tenant_part, _, nonce = reference.partition(".")
        self.assertEqual(int(tenant_part), self.tenant.pk)
        config = self._config()
        self.assertEqual(config.provider, "snelstart")
        self.assertFalse(config.is_active)
        self.assertEqual(config.credentials[sc.PENDING_KEY]["nonce"], nonce)

    def test_refused_while_coupled_to_another_package(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        with self.assertRaisesMessage(AccountingSyncError, "Ontkoppel eerst"):
            sc.activation_url(self.tenant, "https://x/", scopes_akkoord=True)

    def test_refused_without_scope_akkoord(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "Vink eerst aan"):
            sc.activation_url(self.tenant, "https://x/", scopes_akkoord=False)
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    def test_akkoord_is_logged_with_the_scopes(self) -> None:
        self._reference()
        entry = ActivityLog.objects.get(tenant=self.tenant, action="accounting_snelstart_activate")
        self.assertEqual(entry.changes, {"scopes_akkoord": True, "scopes": list(sc.SCOPES)})

    def test_scopes_are_the_eleven_in_use(self) -> None:
        self.assertEqual(
            set(sc.SCOPES),
            {
                "settings:read",
                "boekhouden:read",
                "boekhouden:write",
                "documenten:read",
                "documenten:write",
                "kas:read",
                "kas:write",
                "relaties:read",
                "relaties:write",
                "memoriaal:write",
                "orders:read",
            },
        )

    @override_settings(SNELSTART_APP_SHORTNAME="")
    def test_not_available_without_tile(self) -> None:
        with self.assertRaises(AccountingSyncError):
            sc.activation_url(self.tenant, "https://x/", scopes_akkoord=True)


class ShortNameTests(CouplingBase):
    def test_app_short_name_comes_from_settings(self) -> None:
        self.assertEqual(sc.app_short_name(), "madeflowtest")


class ReconnectTests(CouplingBase):
    """Opnieuw koppelen terwijl de koppeling nog aan staat, bijvoorbeeld bij een dode sleutel."""

    _CHOICES: dict[str, Any] = {
        "snelstart_setup": {"revenue_journal": "d1"},
        "tussendoor_tot": "2026-12-01",
        "tussendoor_zelf": {"tot": "2026-12-01"},
    }

    def _coupled(self, administration: str = "adm-1") -> AccountingConfig:
        return AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                **self._CHOICES,
                "selected_admin_id": administration,
                "bearer_token": "oud",
                sc.COUPLED_KEY: "oude-code",
            },
        )

    def _create(self) -> str:
        payload = {
            "ActionType": "Create",
            "ReferenceKey": self._reference(),
            "KoppelSleutel": "nieuwe-sleutel",
        }
        return sc.handle_webhook(payload).code

    @patch(_FETCH, return_value=_META)
    def test_same_administration_keeps_the_setup(self, _fetch: Any) -> None:
        self._coupled()
        self.assertEqual(self._create(), "connected")
        config = self._config()
        self.assertTrue(config.is_active)
        self.assertEqual(get_secret(config.credentials, "client_key"), "nieuwe-sleutel")
        for key, value in self._CHOICES.items():
            self.assertEqual(config.credentials[key], value)
        self.assertNotIn("bearer_token", config.credentials)

    @patch(_FETCH, return_value=_META)
    def test_other_administration_drops_the_setup(self, _fetch: Any) -> None:
        self._coupled("adm-oud")
        self.assertEqual(self._create(), "connected")
        credentials = self._config().credentials
        for key in self._CHOICES:
            self.assertNotIn(key, credentials)
        self.assertEqual(credentials["selected_admin_id"], "adm-1")

    def test_failed_reconnect_keeps_the_setup_for_the_retry(self) -> None:
        self._coupled()
        with patch(_FETCH, side_effect=AccountingSyncError("onbereikbaar")):
            self.assertEqual(self._create(), "connect_failed")
        config = self._config()
        self.assertTrue(sc.can_retry(config))
        with patch(_FETCH, return_value=_META):
            sc.retry_connect(config)
        self.assertEqual(self._config().credentials["snelstart_setup"], {"revenue_journal": "d1"})

    def test_starting_leaves_the_running_coupling_alone(self) -> None:
        self._coupled()
        self._reference()
        config = self._config()
        self.assertTrue(config.is_active)
        self.assertEqual(config.credentials["bearer_token"], "oud")


class ConnectWithKeyTests(CouplingBase):
    @patch(_FETCH, return_value=_META)
    def test_connect_with_key_switches_on_and_keeps_the_codes(self, _fetch: Any) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            credentials={sc.COUPLED_KEY: "n1", "oud": "weg"},
        )
        sc.connect_with_key(config, "sleutel")
        config.refresh_from_db()
        self.assertTrue(config.is_active)
        self.assertEqual(config.credentials[sc.COUPLED_KEY], "n1")
        self.assertNotIn("oud", config.credentials)

    @patch(
        _FETCH,
        return_value={
            **_META,
            "journals": [{"id": "d1", "omschrijving": "Kas", "soort": "Kas", "nummer": 1000}],
            "ledger_accounts": [{"id": "g1", "nummer": 8010, "omschrijving": "Omzet laag"}],
        },
    )
    def test_connect_fills_the_setup_lists(self, _fetch: Any) -> None:
        """Na koppelen zijn de keuzelijsten van de inrichting gevuld (rondgang 1 dec 2026)."""
        from orders.services.providers import snelstart_setup as ss

        config = AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart")
        sc.connect_with_key(config, "sleutel")
        config.refresh_from_db()
        self.assertEqual(config.credentials[ss.JOURNALS_KEY][0]["code"], "d1")
        self.assertEqual(config.credentials[ss.ACCOUNTS_KEY][0]["code"], "8010")

    @patch(_FETCH, side_effect=AccountingSyncError("weg"))
    def test_connect_with_key_failure_stays_off(self, _fetch: Any) -> None:
        config = AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart")
        with self.assertRaises(AccountingSyncError):
            sc.connect_with_key(config, "sleutel")
        config.refresh_from_db()
        self.assertFalse(config.is_active)


class WebhookTests(CouplingBase):
    @patch(_FETCH, return_value=_META)
    def test_create_couples_the_right_bakery(self, _fetch: Any) -> None:
        reference = self._reference()
        out = sc.handle_webhook(
            {"KoppelSleutel": "sleutel-1", "ActionType": "Create", "ReferenceKey": reference}
        )
        self.assertEqual((out.code, out.tenant_id), ("connected", self.tenant.pk))
        config = self._config()
        self.assertTrue(config.is_active)
        self.assertEqual(get_secret(config.credentials, "client_key"), "sleutel-1")
        self.assertEqual(get_secret(config.credentials, "primary_key"), "pk-platform")
        self.assertEqual(config.credentials["selected_admin_id"], "adm-1")
        self.assertNotIn(sc.PENDING_KEY, config.credentials)

    @patch(_FETCH, return_value=_META)
    def test_code_works_once(self, _fetch: Any) -> None:
        reference = self._reference()
        payload = {"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference}
        self.assertEqual(sc.handle_webhook(payload).code, "connected")
        self.assertEqual(sc.handle_webhook(payload).code, "unknown_reference")

    @patch(_FETCH, return_value=_META)
    def test_expired_code_couples_nothing(self, _fetch: Any) -> None:
        reference = self._reference()
        config = self._config()
        config.credentials[sc.PENDING_KEY]["at"] = int(time.time()) - sc.PENDING_SECONDS - 1
        config.save()
        out = sc.handle_webhook(
            {"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference}
        )
        self.assertEqual(out.code, "expired_reference")
        self.assertFalse(self._config().is_active)

    def test_forged_or_foreign_code_does_nothing(self) -> None:
        self._reference()
        forged = f"{self.tenant.pk}.{'g' * 43}"
        for reference in (
            forged,
            "onzin",
            f"{self.tenant.pk + 1}.{'x' * 43}",
        ):
            out = sc.handle_webhook(
                {"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference}
            )
            self.assertEqual(out.code, "unknown_reference")
        self.assertFalse(self._config().is_active)

    @patch(_FETCH, side_effect=AccountingSyncError("SnelStart weg", status_code=503))
    def test_failed_fetch_leaves_coupling_off(self, _fetch: Any) -> None:
        reference = self._reference()
        out = sc.handle_webhook(
            {"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference}
        )
        self.assertEqual(out.code, "connect_failed")
        self.assertFalse(self._config().is_active)

    @patch(_FETCH, side_effect=AccountingSyncError("SnelStart weg", status_code=503))
    def test_failed_connect_can_be_retried_with_the_stored_key(self, _fetch: Any) -> None:
        reference = self._reference()
        sc.handle_webhook({"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference})
        self.assertTrue(sc.can_retry(self._config()))
        _fetch.side_effect = None
        _fetch.return_value = _META
        sc.retry_connect(self._config())
        config = self._config()
        self.assertTrue(config.is_active)
        self.assertEqual(get_secret(config.credentials, "client_key"), "s")
        self.assertFalse(sc.can_retry(config))
        # Delete van SnelStart werkt daarna gewoon op dezelfde code.
        tenant_nonce = reference.partition(".")[2]
        self.assertEqual(config.credentials[sc.COUPLED_KEY], tenant_nonce)

    def test_no_retry_without_a_failed_webhook(self) -> None:
        self._reference()
        self.assertFalse(sc.can_retry(self._config()))
        with self.assertRaises(AccountingSyncError):
            sc.retry_connect(self._config())

    def test_late_create_tells_the_bakery_what_to_do(self) -> None:
        reference = self._reference()
        config = self._config()
        config.credentials[sc.PENDING_KEY]["at"] = int(time.time()) - sc.PENDING_SECONDS - 1
        config.save(update_fields=["credentials"])
        out = sc.handle_webhook(
            {"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference}
        )
        self.assertEqual(out.code, "expired_reference")
        config = self._config()
        self.assertFalse(config.is_active)
        self.assertIn("Verwijder de koppeling", config.last_error)
        self.assertFalse(sc.can_retry(config))

    @patch(_FETCH, return_value=_META)
    def test_regenerate_replaces_the_key(self, _fetch: Any) -> None:
        reference = self._reference()
        sc.handle_webhook(
            {"KoppelSleutel": "oud", "ActionType": "Create", "ReferenceKey": reference}
        )
        out = sc.handle_webhook(
            {"KoppelSleutel": "nieuw", "ActionType": "Regenerate", "ReferenceKey": reference}
        )
        self.assertEqual(out.code, "key_replaced")
        config = self._config()
        self.assertEqual(get_secret(config.credentials, "client_key"), "nieuw")
        self.assertEqual(config.credentials["bearer_token_expires_at"], 0)

    @patch(_FETCH, return_value=_META)
    def test_delete_switches_the_coupling_off(self, _fetch: Any) -> None:
        reference = self._reference()
        sc.handle_webhook({"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference})
        out = sc.handle_webhook(
            {"KoppelSleutel": "", "ActionType": "Delete", "ReferenceKey": reference}
        )
        self.assertEqual(out.code, "disconnected")
        config = self._config()
        self.assertFalse(config.is_active)
        self.assertEqual(get_secret(config.credentials, "client_key"), "")

    def test_regenerate_or_delete_needs_the_current_coupling(self) -> None:
        reference = self._reference()  # nog niet gekoppeld
        for action in ("Regenerate", "Delete"):
            out = sc.handle_webhook(
                {"KoppelSleutel": "s", "ActionType": action, "ReferenceKey": reference}
            )
            self.assertEqual(out.code, "unknown_reference")

    def test_bad_payloads(self) -> None:
        reference = self._reference()
        self.assertEqual(sc.handle_webhook(None).code, "bad_payload")
        self.assertEqual(
            sc.handle_webhook(
                {"ActionType": "Iets", "ReferenceKey": reference, "KoppelSleutel": "s"}
            ).code,
            "bad_payload",
        )
        self.assertEqual(
            sc.handle_webhook({"ActionType": "Create", "ReferenceKey": reference}).code,
            "bad_payload",
        )
