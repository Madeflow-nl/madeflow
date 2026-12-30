"""Tests for tenant-scoped upload path helpers."""

from datetime import datetime
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from core.storage import tenant_upload_path, tenant_upload_path_yearly


class TenantUploadPathTest(SimpleTestCase):
    def test_with_tenant(self) -> None:
        fn = tenant_upload_path("products/images/")
        instance = Mock()
        instance.tenant.pk = 42
        result = fn(instance, "brood.jpg")
        self.assertEqual(result, "tenants/42/products/images/brood.jpg")

    def test_with_tenant_id_only(self) -> None:
        fn = tenant_upload_path("products/images/")
        instance = Mock(spec=["tenant_id"])
        instance.tenant_id = 7
        result = fn(instance, "brood.jpg")
        self.assertEqual(result, "tenants/7/products/images/brood.jpg")

    def test_without_tenant(self) -> None:
        fn = tenant_upload_path("products/images/")
        instance = Mock(spec=[])  # no tenant attr
        result = fn(instance, "brood.jpg")
        self.assertEqual(result, "shared/products/images/brood.jpg")


class TenantUploadPathYearlyTest(SimpleTestCase):
    @patch("core.storage.datetime")
    def test_with_tenant_includes_year(self, mock_dt: Mock) -> None:
        mock_dt.now.return_value = datetime(2026, 3, 14)
        fn = tenant_upload_path_yearly("invoices/pdf/")
        instance = Mock()
        instance.tenant.pk = 1
        result = fn(instance, "factuur.pdf")
        self.assertEqual(result, "tenants/1/invoices/pdf/2026/factuur.pdf")

    @patch("core.storage.datetime")
    def test_without_tenant_includes_year(self, mock_dt: Mock) -> None:
        mock_dt.now.return_value = datetime(2025, 12, 31)
        fn = tenant_upload_path_yearly("invoices/pdf/")
        instance = Mock(spec=[])
        result = fn(instance, "factuur.pdf")
        self.assertEqual(result, "shared/invoices/pdf/2025/factuur.pdf")
