"""Regressietests voor de fail-closed outbound HTTPS-policy."""

from __future__ import annotations

import socket
from unittest.mock import patch

from django.test import SimpleTestCase

from payments.outbound_url import (
    MAX_REDIRECTS,
    OutboundUrlError,
    validate_outbound_url,
    validate_redirect_target,
)

_DNS = "payments.outbound_url.socket.getaddrinfo"
_PUBLIC_V4 = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
_PUBLIC_V6 = (
    socket.AF_INET6,
    socket.SOCK_STREAM,
    6,
    "",
    ("2606:4700:4700::1111", 443, 0, 0),
)


class ValidateOutboundUrlSyntaxTests(SimpleTestCase):
    """De URL-vorm faalt dicht voordat DNS nodig is."""

    def test_accepts_public_https_hostname_and_returns_all_addresses(self) -> None:
        with patch(_DNS, return_value=[_PUBLIC_V6, _PUBLIC_V4]) as mock_dns:
            target = validate_outbound_url("https://btcpay.example.nl/api")

        self.assertEqual(target.url, "https://btcpay.example.nl/api")
        self.assertEqual(target.ip_addresses, ("2606:4700:4700::1111", "93.184.216.34"))
        mock_dns.assert_called_once_with("btcpay.example.nl", 443, type=socket.SOCK_STREAM)

    def test_accepts_valid_custom_https_port(self) -> None:
        with patch(_DNS, return_value=[_PUBLIC_V4]) as mock_dns:
            validate_outbound_url("https://btcpay.example.nl:8443")

        mock_dns.assert_called_once_with("btcpay.example.nl", 8443, type=socket.SOCK_STREAM)

    def test_rejects_non_https_schemes(self) -> None:
        for url in (
            "http://public.example",
            "ftp://public.example",
            "file:///etc/passwd",
            "public.example",
        ):
            with self.subTest(url=url), self.assertRaises(OutboundUrlError):
                validate_outbound_url(url)

    def test_rejects_missing_or_malformed_host(self) -> None:
        for url in ("", "https://", "https:///pad", "https://[::1", "https://public.example/\x00"):
            with self.subTest(url=url), self.assertRaises(OutboundUrlError):
                validate_outbound_url(url)

    def test_rejects_userinfo(self) -> None:
        for url in (
            "https://user@public.example",
            "https://user:secret@public.example",
            "https://@public.example",
        ):
            with self.subTest(url=url), self.assertRaises(OutboundUrlError) as error:
                validate_outbound_url(url)
            self.assertNotIn("secret", str(error.exception))

    def test_rejects_invalid_ports(self) -> None:
        for url in (
            "https://public.example:0",
            "https://public.example:",
            "https://public.example:70000",
            "https://public.example:niet-een-poort",
        ):
            with self.subTest(url=url), self.assertRaises(OutboundUrlError):
                validate_outbound_url(url)

    def test_rejects_localhost_names_without_dns(self) -> None:
        for url in (
            "https://localhost",
            "https://localhost.",
            "https://service.localhost",
        ):
            with self.subTest(url=url), patch(_DNS) as mock_dns:
                with self.assertRaises(OutboundUrlError):
                    validate_outbound_url(url)
                mock_dns.assert_not_called()


class ValidateOutboundUrlAddressTests(SimpleTestCase):
    """Directe adressen en ieder DNS-antwoord moeten publiek zijn."""

    def test_accepts_public_ipv4_and_ipv6_literals_without_dns(self) -> None:
        urls = (
            "https://93.184.216.34/api",
            "https://[2606:4700:4700::1111]/api",
        )
        for url in urls:
            with self.subTest(url=url), patch(_DNS) as mock_dns:
                target = validate_outbound_url(url)
                self.assertEqual(target.url, url)
                self.assertEqual(len(target.ip_addresses), 1)
                mock_dns.assert_not_called()

    def test_rejects_non_public_ipv4_literals_without_dns(self) -> None:
        addresses = (
            "127.0.0.1",
            "10.0.0.1",
            "169.254.169.254",
            "224.0.0.1",
            "192.0.2.1",
            "0.0.0.0",  # noqa: S104 - synthetisch geblokkeerd doeladres
        )
        for address in addresses:
            with self.subTest(address=address), patch(_DNS) as mock_dns:
                with self.assertRaises(OutboundUrlError):
                    validate_outbound_url(f"https://{address}")
                mock_dns.assert_not_called()

    def test_rejects_non_public_ipv6_literals_without_dns(self) -> None:
        addresses = (
            "::1",
            "fe80::1",
            "fc00::1",
            "ff02::1",
            "2001:db8::1",
            "::",
        )
        for address in addresses:
            with self.subTest(address=address), patch(_DNS) as mock_dns:
                with self.assertRaises(OutboundUrlError):
                    validate_outbound_url(f"https://[{address}]")
                mock_dns.assert_not_called()

    def test_rejects_ipv6_scope_identifier_without_dns(self) -> None:
        with patch(_DNS) as mock_dns, self.assertRaises(OutboundUrlError):
            validate_outbound_url("https://[fe80::1%25eth0]")
        mock_dns.assert_not_called()

    def test_rejects_dns_set_when_one_answer_is_private(self) -> None:
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))
        with patch(_DNS, return_value=[_PUBLIC_V4, private]):
            with self.assertRaises(OutboundUrlError):
                validate_outbound_url("https://mixed.example")

    def test_rejects_each_non_public_dns_category(self) -> None:
        addresses = (
            "127.0.0.1",
            "10.0.0.1",
            "169.254.169.254",
            "224.0.0.1",
            "192.0.2.1",
            "0.0.0.0",  # noqa: S104 - synthetisch geblokkeerd DNS-antwoord
            "::1",
            "fe80::1",
            "fc00::1",
            "ff02::1",
            "2001:db8::1",
            "::",
        )
        for address in addresses:
            result = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, 443, 0, 0))
            with self.subTest(address=address), patch(_DNS, return_value=[result]):
                with self.assertRaises(OutboundUrlError):
                    validate_outbound_url("https://blocked.example")

    def test_rejects_unresolvable_hostname(self) -> None:
        with patch(_DNS, side_effect=socket.gaierror):
            with self.assertRaises(OutboundUrlError):
                validate_outbound_url("https://unresolvable.invalid")

    def test_rejects_empty_dns_result(self) -> None:
        with patch(_DNS, return_value=[]):
            with self.assertRaises(OutboundUrlError):
                validate_outbound_url("https://empty.example")

    def test_rejects_malformed_dns_address(self) -> None:
        malformed = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("geen-ip", 443))
        with patch(_DNS, return_value=[malformed]):
            with self.assertRaises(OutboundUrlError):
                validate_outbound_url("https://malformed.example")

    def test_rejects_unsupported_dns_address_family(self) -> None:
        unsupported = (socket.AF_UNSPEC, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch(_DNS, return_value=[unsupported]):
            with self.assertRaises(OutboundUrlError):
                validate_outbound_url("https://unsupported.example")


class ValidateRedirectTargetTests(SimpleTestCase):
    """Iedere redirect wordt opnieuw opgelost, gevalideerd en begrensd."""

    def test_accepts_relative_redirect_and_resolves_again(self) -> None:
        with patch(_DNS, return_value=[_PUBLIC_V4]) as mock_dns:
            target = validate_redirect_target(
                "https://public.example/api/start",
                "../next",
                redirects_followed=0,
            )

        self.assertEqual(target.url, "https://public.example/next")
        mock_dns.assert_called_once()

    def test_accepts_last_allowed_redirect(self) -> None:
        with patch(_DNS, return_value=[_PUBLIC_V4]):
            target = validate_redirect_target(
                "https://public.example/start",
                "/last",
                redirects_followed=MAX_REDIRECTS - 1,
            )

        self.assertEqual(target.url, "https://public.example/last")

    def test_rejects_redirect_to_private_address(self) -> None:
        with self.assertRaises(OutboundUrlError):
            validate_redirect_target(
                "https://public.example/start",
                "https://127.0.0.1/admin",
                redirects_followed=0,
            )

    def test_rejects_https_downgrade(self) -> None:
        with self.assertRaises(OutboundUrlError):
            validate_redirect_target(
                "https://public.example/start",
                "http://public.example/next",
                redirects_followed=0,
            )

    def test_rejects_missing_location(self) -> None:
        for location in (None, "", "   "):
            with self.subTest(location=location), self.assertRaises(OutboundUrlError):
                validate_redirect_target(
                    "https://public.example/start",
                    location,
                    redirects_followed=0,
                )

    def test_rejects_redirect_over_limit_before_dns(self) -> None:
        with patch(_DNS) as mock_dns, self.assertRaises(OutboundUrlError):
            validate_redirect_target(
                "https://public.example/start",
                "/too-far",
                redirects_followed=MAX_REDIRECTS,
            )
        mock_dns.assert_not_called()

    def test_rejects_negative_redirect_counter(self) -> None:
        with self.assertRaises(OutboundUrlError):
            validate_redirect_target(
                "https://public.example/start",
                "/next",
                redirects_followed=-1,
            )
