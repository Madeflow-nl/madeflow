"""Datasetidentiteit blijft expliciet en verandert bestaande tenants niet."""

from __future__ import annotations

from core.models import Tenant
from core.test_base import TwoTenantTestCase


class FictieveDemoDatasetTests(TwoTenantTestCase):
    def test_existing_tenants_default_to_unmarked_data(self) -> None:
        self.assertEqual(self.tenant.demo_dataset, "")
        self.assertEqual(self.other_tenant.demo_dataset, "")
        self.assertFalse(Tenant._meta.get_field("demo_dataset").editable)

    def test_dataset_marker_persists_only_on_selected_tenant(self) -> None:
        self.tenant.demo_dataset = "fictief-v1"
        self.tenant.save(update_fields=["demo_dataset"])
        self.tenant.refresh_from_db()
        self.other_tenant.refresh_from_db()
        self.assertEqual(self.tenant.demo_dataset, "fictief-v1")
        self.assertEqual(self.other_tenant.demo_dataset, "")
