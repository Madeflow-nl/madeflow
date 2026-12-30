"""Het ontvangstadres en de knop voor koppelen via SnelStart (certificering)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from django.test import Client, override_settings
from django.urls import reverse

from core.exceptions import AccountingSyncError
from orders.models import AccountingConfig
from orders.services import snelstart_coupling as sc
from orders.tests_services_snelstart_coupling import _FETCH, _META, CouplingBase


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl")
class WebhookEndpointTests(CouplingBase):
    @patch(_FETCH, return_value=_META)
    def test_endpoint_couples_and_always_answers_the_same(self, _fetch: Any) -> None:
        reference = self._reference()
        client = Client()
        good = client.post(
            "/webhooks/snelstart/lifecycle/",
            data=json.dumps(
                {"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference}
            ),
            content_type="application/json",
            HTTP_HOST="madeflow.nl",
        )
        bad = client.post(
            "/webhooks/snelstart/lifecycle/",
            data=json.dumps({"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": "nep"}),
            content_type="application/json",
            HTTP_HOST="madeflow.nl",
        )
        self.assertEqual((good.status_code, bad.status_code), (200, 200))
        self.assertEqual(good.json()["status"], bad.json()["status"])
        self.assertTrue(self._config().is_active)

    def test_endpoint_survives_garbage(self) -> None:
        resp = Client().post(
            "/webhooks/snelstart/lifecycle/",
            data=b"\xff\xfe",
            content_type="text/plain",
            HTTP_HOST="madeflow.nl",
        )
        self.assertEqual(resp.status_code, 200)


class ActivateViewTests(CouplingBase):
    def test_owner_is_sent_to_snelstart(self) -> None:
        resp = self.client.post(
            reverse("orders:accounting_snelstart_activate"), {"scopes_akkoord": "on"}
        )
        # Doorstuurpagina met meta-refresh, geen 302 (CSP form-action 'self').
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "settings/snelstart_doorsturen.html")
        url = resp.context["activation_url"]
        self.assertTrue(url.startswith(sc.ACTIVATE_BASE + "madeflowtest?"))
        self.assertIn("referenceKey=", url)
        self.assertIn("successUrl=", url)
        self.assertContains(resp, 'http-equiv="refresh"')
        self.assertContains(resp, "web.snelstart.nl/couplings/activate/madeflowtest?")

    def test_without_akkoord_goes_back_with_a_message(self) -> None:
        resp = self.client.post(reverse("orders:accounting_snelstart_activate"))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("snelstart.nl", resp["Location"])
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    def test_get_is_not_allowed(self) -> None:
        self.assertEqual(
            self.client.get(reverse("orders:accounting_snelstart_activate")).status_code, 405
        )

    @override_settings(SNELSTART_APP_SHORTNAME="")
    def test_not_available_goes_back_with_a_message(self) -> None:
        resp = self.client.post(
            reverse("orders:accounting_snelstart_activate"), {"scopes_akkoord": "on"}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("snelstart.nl", resp["Location"])


class ScopeListRenderTests(CouplingBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])

    def _page(self) -> str:
        resp = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_button_shows_every_scope_and_the_box(self) -> None:
        html = self._page()
        self.assertIn('name="scopes_akkoord"', html)
        self.assertIn(':disabled="!akkoord"', html)
        for scope in sc.SCOPES:
            self.assertIn(scope, html)

    def test_active_coupling_keeps_showing_the_scopes(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart", is_active=True)
        html = self._page()
        # Het vinkje hoort alleen bij het blok "Koppel opnieuw" (3 dec 2026).
        self.assertEqual(html.count('name="scopes_akkoord"'), 1)
        block = html.split('data-testid="snelstart-opnieuw"')[1].split("</form>")[0]
        self.assertIn('name="scopes_akkoord"', block)
        self.assertIn("memoriaal:write", html)
        self.assertNotIn("<small>rapportage</small>", html)


class RetryViewTests(CouplingBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])

    def _fail_create(self) -> None:
        reference = self._reference()
        with patch(_FETCH, side_effect=AccountingSyncError("SnelStart weg")):
            sc.handle_webhook(
                {"KoppelSleutel": "s", "ActionType": "Create", "ReferenceKey": reference}
            )

    def test_tab_offers_retry_after_a_failed_create(self) -> None:
        self._fail_create()
        html = self.client.get(
            reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        ).content.decode()
        self.assertIn(reverse("orders:accounting_snelstart_retry"), html)

    def test_retry_couples_and_goes_back_to_the_tab(self) -> None:
        self._fail_create()
        with patch(_FETCH, return_value=_META):
            resp = self.client.post(reverse("orders:accounting_snelstart_retry"))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(AccountingConfig.objects.get(tenant=self.tenant).is_active)

    def test_retry_without_failed_create_changes_nothing(self) -> None:
        resp = self.client.post(reverse("orders:accounting_snelstart_retry"))
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(
            AccountingConfig.objects.filter(tenant=self.tenant, is_active=True).exists()
        )
