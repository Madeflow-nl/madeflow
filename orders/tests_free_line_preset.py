"""Tests voor FreeLinePreset (COMMIT_4): tenant-isolatie, active-helper, clean().

De preset koppelt een vrije verkoop aan een vast BTW-tarief + grootboek zonder
nep-product. De fail-closed ledger-mapping-check zit in de service (COMMIT_5);
hier alleen het model + de manager + de tenant-fail-closed-validatie.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from orders.models import FreeLinePreset


class FreeLinePresetTests(TwoTenantTestCase):
    """Model + manager + clean() voor de per-tenant vrije-verkoop preset."""

    def setUp(self) -> None:
        super().setUp()
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Diversen 9%",
            vat_category=self.vat_laag,
            ledger_category="8001",
            sort_order=1,
        )

    def test_str_is_name(self) -> None:
        self.assertEqual(str(self.preset), "Diversen 9%")

    def test_ledger_category_stored(self) -> None:
        self.preset.refresh_from_db()
        self.assertEqual(self.preset.ledger_category, "8001")

    def test_for_tenant_does_not_leak_other_tenant(self) -> None:
        """for_tenant(A) toont nooit een preset van tenant B."""
        FreeLinePreset.objects.create(
            tenant=self.other_tenant,
            name="Andere Diversen",
            vat_category=self.other_vat_laag,
            ledger_category="8002",
        )
        own = list(FreeLinePreset.objects.for_tenant(self.tenant))
        self.assertEqual(own, [self.preset])

    def test_active_filters_inactive(self) -> None:
        """active() laat alleen actieve presets door."""
        inactive = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Oude knop",
            vat_category=self.vat_laag,
            ledger_category="8003",
            is_active=False,
        )
        active = list(FreeLinePreset.objects.for_tenant(self.tenant).active())
        self.assertIn(self.preset, active)
        self.assertNotIn(inactive, active)

    def test_clean_rejects_foreign_tenant_vat_category(self) -> None:
        """fail-closed: een VatCategory van een andere tenant -> ValidationError."""
        bad = FreeLinePreset(
            tenant=self.tenant,
            name="Geleend tarief",
            vat_category=self.other_vat_laag,
            ledger_category="8001",
        )
        with self.assertRaises(ValidationError):
            bad.full_clean()

    def test_clean_accepts_own_tenant_vat_category(self) -> None:
        """Een geldige preset (eigen tenant-VatCategory) doorstaat full_clean()."""
        self.preset.full_clean()  # mag niet raisen

    def test_ordering_by_sort_order(self) -> None:
        """Meta.ordering = sort_order, name."""
        first = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Eerste",
            vat_category=self.vat_laag,
            ledger_category="8004",
            sort_order=0,
        )
        ordered = list(FreeLinePreset.objects.for_tenant(self.tenant))
        self.assertEqual(ordered[0], first)  # sort_order 0 vóór de preset (sort_order 1)
