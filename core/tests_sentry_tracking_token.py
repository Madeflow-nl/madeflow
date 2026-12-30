"""Het volgtoken als lokale variabele gaat niet leesbaar naar Sentry.

Koude blik ronde 2 (BakteamROOD okt 2026): op ``/api/orders/<tracking_token>/``
houdt Sentry bewust de frame-vars (checkoutfouten), maar de variabele
``tracking_token`` zelf (verloopt nooit) moet eruit.
"""

from __future__ import annotations

from typing import Any, cast

from django.test import SimpleTestCase

from core.sentry_filter import before_send


class TrackingTokenFrameVarTests(SimpleTestCase):
    def test_tracking_token_geredigeerd_rest_blijft(self) -> None:
        frame: dict[str, Any] = {
            "module": "shop.views.status",
            "vars": {"tracking_token": "GEHEIM123", "pay_token": "GEHEIM456", "status_code": 400},
        }
        event = {
            "request": {"url": "https://shop.example/api/orders/GEHEIM123/status/"},
            "exception": {
                "values": [{"type": "ValueError", "value": "x", "stacktrace": {"frames": [frame]}}]
            },
        }

        result = before_send(cast(Any, event), {})

        assert result is not None
        self.assertNotIn("GEHEIM123", str(result))
        self.assertNotIn("GEHEIM456", str(result))
        self.assertEqual(frame["vars"]["status_code"], 400)

    def test_plain_token_in_checkout_geredigeerd(self) -> None:
        """Koude blik ronde 3: in de checkout heet het volgtoken plain_token."""
        frame: dict[str, Any] = {
            "module": "orders.services.webshop_checkout",
            "vars": {"plain_token": "GEHEIM789", "lines": 2},
        }
        event = {
            "request": {"url": "https://shop.example/api/orders/"},
            "exception": {
                "values": [{"type": "ValueError", "value": "x", "stacktrace": {"frames": [frame]}}]
            },
        }

        result = before_send(cast(Any, event), {})

        assert result is not None
        self.assertNotIn("GEHEIM789", str(result))
        self.assertEqual(frame["vars"]["lines"], 2)

    def test_result_repr_toont_token_niet(self) -> None:
        from unittest.mock import MagicMock

        from orders.services.webshop_checkout import PlaceWebshopOrderResult

        result = PlaceWebshopOrderResult(
            order=MagicMock(),
            plain_token="GEHEIM789",
            checkout_url=None,
            payment_error=None,
            demo_mode=False,
        )
        self.assertNotIn("GEHEIM789", repr(result))
