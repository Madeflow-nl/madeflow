"""Determinisme-tests voor de gedeelde testinfrastructuur.

Twee fundamenten uit het flaky-tests-traject:

* ``CacheIsolationTests`` - de cache-reset in ``MadeFlowTestCase.setUp`` leegt de
  process-brede LocMemCache (en de domain-cache van ``TenantRoutingMiddleware``)
  vóór elke test-methode. Zonder die reset zou een cache-waarde uit methode A
  zichtbaar blijven in methode B (tenant altijd ``pk=1``, dus keys als
  ``brandkit:1`` overleven 24u) - een klassieke bron van flaky tests.
* ``FrozenTimeTests`` - ``FrozenTimeMixin`` bevriest ``timezone.now()`` en
  ``timezone.localdate()`` op Django-bronniveau op een vaste datum.

Django draait test-methodes binnen een klasse in alfabetische volgorde, dus
``test_a_*`` loopt gegarandeerd vóór ``test_b_*``.
"""

from __future__ import annotations

from django.core.cache import cache
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase


class CacheIsolationTests(MadeFlowTestCase):
    """Bewijst dat een in methode A gecachte waarde niet in methode B lekt."""

    CANARY_KEY = "lek_canary"

    def test_a_set_cache_value(self) -> None:
        """Zet een canary in de cache; binnen deze methode is hij zichtbaar."""
        cache.set(self.CANARY_KEY, "A")
        self.assertEqual(cache.get(self.CANARY_KEY), "A")

    def test_b_cache_value_does_not_leak(self) -> None:
        """De canary uit methode A is hier weg dankzij de setUp-reset."""
        self.assertIsNone(cache.get(self.CANARY_KEY))


class FrozenTimeTests(FrozenTimeMixin, MadeFlowTestCase):
    """Bewijst dat FrozenTimeMixin tijd op Django-bronniveau bevriest."""

    def test_now_is_frozen(self) -> None:
        """timezone.now() geeft FIXED_NOW terug, ongeacht de echte wall-clock."""
        self.assertEqual(timezone.now(), timezone.make_aware(self.FIXED_NOW))

    def test_localdate_is_frozen(self) -> None:
        """timezone.localdate() geeft de bevroren datum terug."""
        self.assertEqual(timezone.localdate(), self.FIXED_NOW.date())
