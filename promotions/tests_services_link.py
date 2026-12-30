"""Deeplink-code in de sessie: alleen voor deze bakkerij, met de vlag aan, één keer af te geven."""

from __future__ import annotations

from typing import Any

from core.test_base import TwoTenantTestCase
from promotions.services.link import SESSION_KEY, remember_promo_link, take_promo_link


class PromoLinkServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.session: dict[str, Any] = {}

    def test_remember_and_take_once(self) -> None:
        self.assertTrue(remember_promo_link(self.session, self.tenant, "BROODJECADEAU"))
        self.assertEqual(take_promo_link(self.session, self.tenant), "BROODJECADEAU")
        self.assertEqual(take_promo_link(self.session, self.tenant), "")

    def test_empty_code_or_flag_off_remembers_nothing(self) -> None:
        self.assertFalse(remember_promo_link(self.session, self.tenant, ""))
        self.assertFalse(remember_promo_link(self.session, self.other_tenant, "BROODJECADEAU"))
        self.assertNotIn(SESSION_KEY, self.session)

    def test_other_tenant_or_garbage_gives_nothing(self) -> None:
        remember_promo_link(self.session, self.tenant, "BROODJECADEAU")
        self.other_tenant.promo_codes_enabled = True
        self.assertEqual(take_promo_link(self.session, self.other_tenant), "")
        self.session[SESSION_KEY] = "BROODJECADEAU"  # oude of verknoeide vorm
        self.assertEqual(take_promo_link(self.session, self.tenant), "")
