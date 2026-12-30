"""Endpoint-tests voor POST /customers/api/<customer_id>/reactivate-email/."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer


class ReactivateCustomerEmailEndpointTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.email_invalid = True
        self.customer.email_invalid_reason = "Het e-mailadres bestaat niet of is ongeldig."
        self.customer.email_invalid_at = timezone.now()
        self.customer.save()

    def _url(self, customer_id: int) -> str:
        return reverse("customers:api_reactivate_email", args=[customer_id])

    @patch("notifications.services.resend.remove_from_suppression_list", return_value=True)
    def test_happy_post_200_flag_reset(self, mock_remove: MagicMock) -> None:
        resp = self.client.post(self._url(self.customer.pk))
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body["email_invalid"], False)
        mock_remove.assert_called_once_with(self.tenant, "klant@example.com")

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.email_invalid)

    @patch("notifications.services.resend.remove_from_suppression_list", return_value=False)
    def test_suppression_fails_502_no_flag_reset(self, mock_remove: MagicMock) -> None:
        """Fail-closed: 502 en flag blijft True bij suppression-fout."""
        resp = self.client.post(self._url(self.customer.pk))
        self.assertEqual(resp.status_code, 502)
        mock_remove.assert_called_once_with(self.tenant, "klant@example.com")

        self.customer.refresh_from_db()
        self.assertTrue(self.customer.email_invalid)

    @patch("notifications.services.resend.remove_from_suppression_list", return_value=True)
    def test_other_tenant_customer_404(self, mock_remove: MagicMock) -> None:
        """Klant van een andere tenant -> 404, geen suppression-call."""
        other_tenant = Tenant.objects.create(
            name="OtherBakery", slug="otherbakery", domain="otherbakery.example.com"
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant,
            email="ander@example.com",
            price_category=self.price_category,
            email_invalid=True,
            email_invalid_reason="Het e-mailadres bestaat niet of is ongeldig.",
            email_invalid_at=timezone.now(),
        )

        resp = self.client.post(self._url(other_customer.pk))
        self.assertEqual(resp.status_code, 404)
        mock_remove.assert_not_called()

        other_customer.refresh_from_db()
        self.assertTrue(other_customer.email_invalid)

    @patch("notifications.services.resend.remove_from_suppression_list", return_value=True)
    def test_low_role_403(self, mock_remove: MagicMock) -> None:
        """ROLE_CASHIER haalt de ROLE_EMPLOYEE-drempel niet -> 403, geen suppression-call."""
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )

        resp = self.client.post(self._url(self.customer.pk))
        self.assertEqual(resp.status_code, 403)
        mock_remove.assert_not_called()
