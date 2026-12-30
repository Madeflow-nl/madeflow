"""Tests voor de email-queue token-bucket rate-limiter.

Gebruikt fakeredis (geen Lua-script, Python-side WATCH/MULTI/EXEC).
"""

from __future__ import annotations

from unittest.mock import patch

import fakeredis
from django.test import SimpleTestCase

from notifications.email_queue import rate_limit


class TokenBucketTests(SimpleTestCase):
    def setUp(self) -> None:
        self._fake = fakeredis.FakeRedis()
        patcher = patch("notifications.email_queue.rate_limit.get_redis", return_value=self._fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_first_acquire_succeeds(self) -> None:
        ok, wait = rate_limit.acquire("test:1", refill_per_sec=4.0)
        self.assertTrue(ok)
        self.assertEqual(wait, 0.0)

    def test_burst_within_capacity(self) -> None:
        # capacity = rate * 2 = 8. Eerste 8 acquires moeten allemaal slagen
        # zolang ze direct na elkaar gebeuren (geen significante refill).
        results = [rate_limit.acquire("test:burst", refill_per_sec=4.0)[0] for _ in range(8)]
        self.assertEqual(results, [True] * 8)

    def test_over_capacity_blocks(self) -> None:
        for _ in range(8):
            rate_limit.acquire("test:over", refill_per_sec=4.0)
        ok, wait = rate_limit.acquire("test:over", refill_per_sec=4.0)
        self.assertFalse(ok)
        self.assertGreater(wait, 0.0)
        self.assertLessEqual(wait, 1.0)  # wait < 1 / refill_rate = 0.25s + marge

    def test_refill_over_time(self) -> None:
        # Gemockte klok i.p.v. echte sleep: deterministisch, geen wandklok-afhankelijkheid.
        with patch("notifications.email_queue.rate_limit.time") as mock_time:
            mock_time.time.return_value = 1000.0
            # Drain de bucket.
            for _ in range(8):
                rate_limit.acquire("test:refill", refill_per_sec=4.0)
            ok, wait = rate_limit.acquire("test:refill", refill_per_sec=4.0)
            self.assertFalse(ok)

            # Laat ~0.3s verstrijken (refill 1 / rate = 0.25s + marge -> 1.2 token).
            mock_time.time.return_value = 1000.3
            ok, _ = rate_limit.acquire("test:refill", refill_per_sec=4.0)
            self.assertTrue(ok)

    def test_two_scopes_are_independent(self) -> None:
        # Drain scope A.
        for _ in range(8):
            rate_limit.acquire("scope:A", refill_per_sec=4.0)
        ok_a, _ = rate_limit.acquire("scope:A", refill_per_sec=4.0)
        self.assertFalse(ok_a)

        # Scope B onaangeroerd, moet vol zijn.
        ok_b, wait_b = rate_limit.acquire("scope:B", refill_per_sec=4.0)
        self.assertTrue(ok_b)
        self.assertEqual(wait_b, 0.0)

    def test_global_caps_independently_of_tenant(self) -> None:
        # Simuleer: tenant heeft veel ruimte (rate 10), global is strenger (rate 2).
        # Verifieer dat de bucket met laagste rate sneller leeg raakt.
        for _ in range(4):
            rate_limit.acquire("tenant:42", refill_per_sec=10.0)
            rate_limit.acquire("global", refill_per_sec=2.0)
        # tenant: 4/20 = nog 16 ruimte
        ok_t, _ = rate_limit.acquire("tenant:42", refill_per_sec=10.0)
        self.assertTrue(ok_t)
        # global: 4/4 = leeg (capacity = rate * 2 = 4)
        ok_g, wait_g = rate_limit.acquire("global", refill_per_sec=2.0)
        self.assertFalse(ok_g)
        self.assertGreater(wait_g, 0.0)
