"""Tests voor core.services.ip_bucket: IPv6 telt per /64."""

from __future__ import annotations

from django.test import SimpleTestCase

from core.services.ip_bucket import ip_bucket


class IpBucketTests(SimpleTestCase):
    def test_ipv4_unchanged(self) -> None:
        self.assertEqual(ip_bucket("203.0.113.7"), "203.0.113.7")

    def test_ipv6_same_64_shares_bucket(self) -> None:
        self.assertEqual(
            ip_bucket("2001:db8:1:2::1"), ip_bucket("2001:db8:1:2:ffff:ffff:ffff:ffff")
        )
        self.assertEqual(ip_bucket("2001:db8:1:2::1"), "2001:db8:1:2::/64")

    def test_ipv6_other_64_other_bucket(self) -> None:
        self.assertNotEqual(ip_bucket("2001:db8:1:2::1"), ip_bucket("2001:db8:1:3::1"))

    def test_invalid_returned_as_is(self) -> None:
        self.assertEqual(ip_bucket("onzin"), "onzin")
