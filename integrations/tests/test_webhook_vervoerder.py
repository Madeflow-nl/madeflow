"""Webhook van de vervoerder op madeflow.nl: token, statusmatrix, taken (COMMIT_20b)."""

from __future__ import annotations

import json
import uuid
from typing import Any
from unittest.mock import patch

from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling

TAAK = "integrations.views.vervoerder_webhook.verwerk_vervoerder_webhook.delay"


@override_settings(ALLOWED_HOSTS=["*"])
class VervoerderWebhookTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.web = Client()

    def _url(self, publiek_id: Any = None, token: str | None = None) -> str:
        return (
            f"/webhooks/vervoerder/{publiek_id or self.koppeling.publiek_id}/"
            f"{token if token is not None else self.koppeling.webhook_token}/"
        )

    def _post(self, body: Any, url: str | None = None) -> Any:
        data = body if isinstance(body, str) else json.dumps(body)
        return self.web.post(
            url or self._url(), data=data, content_type="application/json", HTTP_HOST="madeflow.nl"
        )

    def _hooks(self, *hooks: dict[str, Any]) -> dict[str, Any]:
        return {"data": {"hooks": list(hooks)}}

    def test_geldig_twee_hooks_twee_taken(self) -> None:
        with patch(TAAK) as taak:
            response = self._post(
                self._hooks(
                    {"shipment_id": 1, "account_id": 7, "status": 3, "barcode": "3S1"},
                    {"shipment_id": 2, "status": 7, "barcode": "3S2"},
                    {"status": "success", "shipment_ids": [3], "pdf": "https://x"},
                )
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(taak.call_count, 2)
        self.assertEqual(taak.call_args_list[0].args[0], self.tenant.pk)

    def test_rommel_geeft_200_zonder_taak(self) -> None:
        with patch(TAAK) as taak:
            for body in ("geen json", json.dumps([1, 2]), self._hooks({"shipment_id": 1}), {}):
                with self.subTest(body=body):
                    self.assertEqual(self._post(body).status_code, 200)
        taak.assert_not_called()

    def test_onbekend_publiek_id_200(self) -> None:
        with patch(TAAK) as taak:
            response = self._post(self._hooks(), url=self._url(publiek_id=uuid.uuid4()))
        self.assertEqual(response.status_code, 200)
        taak.assert_not_called()

    def test_fout_token_401(self) -> None:
        with patch(TAAK) as taak:
            response = self._post(
                self._hooks({"shipment_id": 1, "status": 3}),
                url=self._url(token="fout"),
            )
        self.assertEqual(response.status_code, 401)
        taak.assert_not_called()

    def test_inactieve_koppeling_200_geen_taak(self) -> None:
        VervoerderKoppeling.objects.filter(pk=self.koppeling.pk).update(is_active=False)
        with patch(TAAK) as taak:
            response = self._post(self._hooks({"shipment_id": 1, "status": 3}))
        self.assertEqual(response.status_code, 200)
        taak.assert_not_called()

    def test_get_405(self) -> None:
        response = self.web.get(self._url(), HTTP_HOST="madeflow.nl")
        self.assertEqual(response.status_code, 405)
