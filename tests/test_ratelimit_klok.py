"""In tests staat de klok van django-ratelimit stil (bakery_backoffice/test_runner.py).

Anders valt een test met RATELIMIT_ENABLE=True soms over een venstergrens, begint de teller
opnieuw en blijft de rem uit. Onder --parallel gaf dat per volle run een andere rode test.
"""

from __future__ import annotations

from unittest import mock

import django_ratelimit.core as ratelimit_core
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings

from bakery_backoffice.test_runner import RATELIMIT_KLOK


@override_settings(RATELIMIT_ENABLE=True)
class StilstaandeKlokTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def test_klok_van_ratelimit_staat_stil(self) -> None:
        self.assertEqual(ratelimit_core.time.time(), RATELIMIT_KLOK)

    def test_teller_loopt_door_over_een_echte_venstergrens(self) -> None:
        verzoek = RequestFactory().get("/", REMOTE_ADDR="203.0.113.5")
        uitslagen = []
        # De echte klok springt over een minuutgrens; de rem telt gewoon door.
        for nu in (RATELIMIT_KLOK + 59, RATELIMIT_KLOK + 61, RATELIMIT_KLOK + 121):
            with mock.patch("time.time", return_value=float(nu)):
                uitslagen.append(
                    ratelimit_core.is_ratelimited(
                        verzoek, group="klok", key="ip", rate="2/m", increment=True
                    )
                )
        self.assertEqual(uitslagen, [False, False, True])
