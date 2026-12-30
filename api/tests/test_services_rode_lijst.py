"""De rode lijst: modellen, apps en modules die geen agent-sleutel mag raken (ADR-0019 Regel 2)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.services.rode_lijst import is_rode_module, is_rood


class RodeLijstTests(SimpleTestCase):
    def test_modellen_en_apps(self) -> None:
        for label in ("payments.Payment", "core.TenantStaff", "api.AgentToken", "auth.User"):
            with self.subTest(label=label):
                self.assertTrue(is_rood(label))
        for label in ("recipes.Recipe", "products.Product", "sourcing.Levering"):
            with self.subTest(label=label):
                self.assertFalse(is_rood(label))

    def test_modules(self) -> None:
        self.assertTrue(is_rode_module("payments.refund_service"))
        self.assertTrue(is_rode_module("api.services.agent_token"))
        self.assertFalse(is_rode_module("api.services.agent_tokenizer_nep"))
        self.assertFalse(is_rode_module("recipes.services.recipe_update"))
