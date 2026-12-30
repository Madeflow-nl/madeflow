"""Securitytests voor het policy-gebonden BTCPay-transport."""

from __future__ import annotations

import socket
from unittest.mock import MagicMock, patch

import requests
from django.test import SimpleTestCase

from payments.btcpay_transport import (
    _PinnedHttpsAdapter,
    _send_once,
    request,
    validate_btcpay_store_id,
)
from payments.outbound_url import OutboundUrlError, ValidatedOutboundUrl

_DNS = "payments.outbound_url.socket.getaddrinfo"
_SEND_ONCE = "payments.btcpay_transport._send_once"
_PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


def _response(status: int, location: str | None = None) -> MagicMock:
    response = MagicMock(spec=requests.Response)
    response.status_code = status
    response.headers = {} if location is None else {"Location": location}
    return response


class BtcpayStoreIdTests(SimpleTestCase):
    def test_accepts_generated_alphanumeric_store_id(self) -> None:
        store_id = "9CiNzKoANXxmk5ayZngSXrHTiVvvgCrwrpFQd4m2K776"
        self.assertEqual(validate_btcpay_store_id(store_id), store_id)

    def test_rejects_path_and_encoding_characters(self) -> None:
        for store_id in ("../admin", "store/id", "store%2fid", "store?id", "store-id", ""):
            with self.subTest(store_id=store_id), self.assertRaises(ValueError):
                validate_btcpay_store_id(store_id)


class PinnedHttpsAdapterTests(SimpleTestCase):
    def test_pool_connects_to_validated_ip_with_original_tls_hostname(self) -> None:
        prepared = requests.Request("GET", "https://btcpay.example.nl/api").prepare()
        adapter = _PinnedHttpsAdapter("93.184.216.34", "btcpay.example.nl", 443)
        pool = MagicMock()

        with patch.object(
            adapter.poolmanager, "connection_from_host", return_value=pool
        ) as connect:
            result = adapter.get_connection_with_tls_context(prepared, True, proxies={}, cert=None)

        self.assertIs(result, pool)
        self.assertEqual(connect.call_args.args[:3], ("93.184.216.34", 443, "https"))
        pool_kwargs = connect.call_args.kwargs["pool_kwargs"]
        self.assertEqual(pool_kwargs["assert_hostname"], "btcpay.example.nl")
        self.assertEqual(pool_kwargs["server_hostname"], "btcpay.example.nl")

    @patch("payments.btcpay_transport.requests.Session")
    def test_single_request_disables_proxy_and_redirects(self, session_class: MagicMock) -> None:
        response = _response(200)
        session = session_class.return_value
        session.request.return_value = response
        target = ValidatedOutboundUrl("https://btcpay.example.nl:8443/api", ("93.184.216.34",))

        result = _send_once("GET", target, timeout=3, headers={"Authorization": "token x"})

        self.assertIs(result, response)
        self.assertFalse(session.trust_env)
        adapter = session.mount.call_args.args[1]
        self.assertEqual(adapter.ip_address, "93.184.216.34")
        session.request.assert_called_once_with(
            "GET",
            target.url,
            json=None,
            timeout=3,
            headers={"Authorization": "token x", "Host": "btcpay.example.nl:8443"},
            allow_redirects=False,
            proxies={},
            stream=False,
        )
        session.close.assert_called_once()


class BtcpayRedirectTests(SimpleTestCase):
    @patch(_SEND_ONCE)
    def test_streamingmodus_wordt_op_iedere_redirect_behouden(self, send_once: MagicMock) -> None:
        redirect = _response(302, "/api/next")
        final = _response(200)
        send_once.side_effect = [redirect, final]

        with patch(_DNS, return_value=_PUBLIC):
            request(
                "GET",
                "https://btcpay.example.nl/api/start",
                timeout=3,
                stream=True,
            )

        self.assertEqual(send_once.call_count, 2)
        self.assertTrue(all(call.kwargs["stream"] for call in send_once.call_args_list))

    @patch(_SEND_ONCE)
    def test_safe_relative_get_redirect_is_followed(self, send_once: MagicMock) -> None:
        redirect = _response(302, "/api/next")
        final = _response(200)
        send_once.side_effect = [redirect, final]

        with patch(_DNS, return_value=_PUBLIC):
            result = request("GET", "https://btcpay.example.nl/api/start", timeout=3)

        self.assertIs(result, final)
        self.assertEqual(send_once.call_count, 2)
        redirect.close.assert_called_once()

    @patch(_SEND_ONCE)
    def test_private_redirect_is_rejected_before_second_request(self, send_once: MagicMock) -> None:
        redirect = _response(302, "https://127.0.0.1/admin")
        send_once.return_value = redirect

        with patch(_DNS, return_value=_PUBLIC), self.assertRaises(OutboundUrlError):
            request("GET", "https://btcpay.example.nl/api", timeout=3)

        send_once.assert_called_once()
        redirect.close.assert_called_once()

    @patch(_SEND_ONCE)
    def test_redirect_without_location_is_rejected(self, send_once: MagicMock) -> None:
        redirect = _response(302)
        send_once.return_value = redirect

        with patch(_DNS, return_value=_PUBLIC), self.assertRaises(OutboundUrlError):
            request("GET", "https://btcpay.example.nl/api", timeout=3)

        send_once.assert_called_once()
        redirect.close.assert_called_once()

    @patch(_SEND_ONCE)
    def test_cross_origin_redirect_is_rejected_without_leaking_header(
        self, send_once: MagicMock
    ) -> None:
        redirect = _response(307, "https://other.example/api")
        send_once.return_value = redirect

        with patch(_DNS, return_value=_PUBLIC), self.assertRaises(OutboundUrlError):
            request(
                "GET",
                "https://btcpay.example.nl/api",
                timeout=3,
                headers={"Authorization": "token geheim"},
            )

        send_once.assert_called_once()
        redirect.close.assert_called_once()

    @patch(_SEND_ONCE)
    def test_post_302_is_not_replayed(self, send_once: MagicMock) -> None:
        redirect = _response(302, "/ander-pad")
        send_once.return_value = redirect

        with patch(_DNS, return_value=_PUBLIC), self.assertRaises(OutboundUrlError):
            request("POST", "https://btcpay.example.nl/api", timeout=3, json={"amount": "5"})

        send_once.assert_called_once()
        redirect.close.assert_called_once()

    @patch(_SEND_ONCE)
    def test_same_origin_post_307_is_followed_without_method_change(
        self, send_once: MagicMock
    ) -> None:
        redirect = _response(307, "/api/next")
        final = _response(200)
        send_once.side_effect = [redirect, final]

        with patch(_DNS, return_value=_PUBLIC):
            result = request(
                "POST",
                "https://btcpay.example.nl/api",
                timeout=3,
                json={"amount": "5"},
            )

        self.assertIs(result, final)
        self.assertEqual(send_once.call_args_list[1].args[0], "POST")

    @patch(_SEND_ONCE)
    def test_fourth_redirect_is_rejected(self, send_once: MagicMock) -> None:
        send_once.side_effect = [
            _response(307, "/hop-1"),
            _response(307, "/hop-2"),
            _response(307, "/hop-3"),
            _response(307, "/hop-4"),
        ]

        with patch(_DNS, return_value=_PUBLIC), self.assertRaises(OutboundUrlError):
            request("GET", "https://btcpay.example.nl/start", timeout=3)

        self.assertEqual(send_once.call_count, 4)
