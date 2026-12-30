"""Tests voor het HeldCart-model (opgeslagen kassa-mandje = los kladje).

Dekt: aanmaken + veld-defaults, tenant-isolatie via ``for_tenant`` (tenant A mag
het kladje van tenant B nooit zien) en de ``__str__``-weergave.
"""

from __future__ import annotations

from django.contrib.auth.models import User

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from kassa.models import HeldCart


class HeldCartModelTests(TwoTenantTestCase):
    """Datalaag van de parked-sale: aanmaken, scoping, defaults."""

    def _maak_kladje(self, tenant: Tenant, cashier: User, label: str = "Tafel 3") -> HeldCart:
        return HeldCart.objects.create(
            tenant=tenant,
            cashier=cashier,
            label=label,
            lines=[{"productName": "Volkoren", "qty": 2}],
        )

    def test_aanmaken_zet_velden(self) -> None:
        """Een kladje bewaart label + regels en hoort bij tenant en medewerker."""
        kladje = self._maak_kladje(self.tenant, self.user)

        self.assertEqual(kladje.label, "Tafel 3")
        self.assertEqual(kladje.tenant, self.tenant)
        self.assertEqual(kladje.cashier, self.user)
        self.assertEqual(kladje.lines, [{"productName": "Volkoren", "qty": 2}])
        self.assertIsNotNone(kladje.created_at)

    def test_resumed_at_default_none(self) -> None:
        """Een vers kladje is nog niet teruggeladen, dus resumed_at is leeg."""
        kladje = self._maak_kladje(self.tenant, self.user)

        self.assertIsNone(kladje.resumed_at)

    def test_lines_default_lege_lijst(self) -> None:
        """Zonder regels is lines een lege lijst (geen None)."""
        kladje = HeldCart.objects.create(tenant=self.tenant, cashier=self.user, label="Leeg")

        self.assertEqual(kladje.lines, [])

    def test_for_tenant_isoleert_tussen_tenants(self) -> None:
        """tenant A mag het kladje van tenant B nooit terugkrijgen (IDOR-vangnet)."""
        kladje_a = self._maak_kladje(self.tenant, self.user, label="Tafel A")
        kladje_b = self._maak_kladje(self.other_tenant, self.other_user, label="Tafel B")

        scoped_a = HeldCart.objects.for_tenant(self.tenant)
        scoped_b = HeldCart.objects.for_tenant(self.other_tenant)

        self.assertIn(kladje_a, scoped_a)
        self.assertNotIn(kladje_b, scoped_a)
        self.assertIn(kladje_b, scoped_b)
        self.assertNotIn(kladje_a, scoped_b)

    def test_str_toont_label_en_aantal(self) -> None:
        """__str__ noemt het label, het aantal regels en de tenant."""
        kladje = self._maak_kladje(self.tenant, self.user, label="Tafel 5")

        tekst = str(kladje)
        self.assertIn("Tafel 5", tekst)
        self.assertIn("1 regel(s)", tekst)
