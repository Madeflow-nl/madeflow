"""MyParcel in de registry en koppelen met automatische webhook (COMMIT_22b)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling
from integrations.services.vervoerder_koppeling import koppel_vervoerder
from integrations.vervoerders.base import VervoerderTijdelijkeFout
from integrations.vervoerders.myparcel import MyParcelAdapter
from integrations.vervoerders.registry import adapter_voor, beschikbare_providers

KEY = "GEHEIME-SLEUTEL-123"
REQ = "integrations.vervoerders.myparcel.requests.request"


def _antwoord(
    status: int = 200,
    body: Any = None,
    content: bytes | None = None,
    retry_after: str | None = None,
) -> MagicMock:
    headers = {"Retry-After": retry_after} if retry_after else {}
    response = MagicMock(status_code=status, headers=headers)
    response.json.return_value = body if body is not None else {}
    if body is None and content is None:
        response.json.side_effect = ValueError("geen json")
    response.content = content if content is not None else json.dumps(body or {}).encode()
    return response


GEEN: dict[str, Any] = {"data": {"shipments": []}}


class MyParcelRegistryTests(SimpleTestCase):
    def test_registry_geeft_adapter(self) -> None:
        koppeling = VervoerderKoppeling(provider="myparcel", api_key=KEY, is_active=True)
        self.assertIsInstance(adapter_voor(koppeling), MyParcelAdapter)

    def test_zichtbaar_alleen_met_setting(self) -> None:
        with override_settings(VERVOERDER_MYPARCEL_ZICHTBAAR=False):
            self.assertNotIn("myparcel", dict(beschikbare_providers()))
        with override_settings(VERVOERDER_MYPARCEL_ZICHTBAAR=True):
            self.assertIn("myparcel", dict(beschikbare_providers()))


@override_settings(VERVOERDER_MYPARCEL_ZICHTBAAR=True)
class MyParcelKoppelenTests(TwoTenantTestCase):
    def test_koppelen_registreert_webhook(self) -> None:
        leeg: dict[str, Any] = {"data": {"webhook_subscriptions": []}}
        with patch(
            REQ, side_effect=[_antwoord(body=GEEN), _antwoord(body=leeg), _antwoord(body={})]
        ) as req:
            koppeling = koppel_vervoerder(
                tenant=self.tenant, provider="myparcel", api_key=KEY, actor=self.user
            )
        self.assertTrue(koppeling.is_active)
        url = req.call_args.kwargs["json"]["data"]["webhook_subscriptions"][0]["url"]
        self.assertIn(str(koppeling.publiek_id), url)

    def test_registratie_faalt_niets_actief(self) -> None:
        with patch(REQ, side_effect=[_antwoord(body=GEEN), _antwoord(500)]):
            with self.assertRaises(VervoerderTijdelijkeFout):
                koppel_vervoerder(
                    tenant=self.tenant, provider="myparcel", api_key=KEY, actor=self.user
                )
        self.assertFalse(
            VervoerderKoppeling.objects.for_tenant(self.tenant).filter(is_active=True).exists()
        )
