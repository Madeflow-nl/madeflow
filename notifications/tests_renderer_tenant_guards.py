"""Bewijs voor de expliciete tenantgrens vóór mailrendering."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.models import CustomerAccount
from core.models import TenantStaff
from notifications.email_queue import _renderers, _renderers_staff, _renderers_verzenden
from notifications.exceptions import MailgunPermanent
from orders.models import Order


class RendererTenantGuardTests(SimpleTestCase):
    def test_foreign_tenant_is_rejected_before_rendering(self) -> None:
        names = (
            "render_ready_for_pickup",
            "render_order_confirmation",
            "render_order_payment_request",
            "render_order_confirmation_on_account",
            "render_payment_failed",
            "render_order_shipped",
            "render_order_cancelled",
            "render_new_order_bakery",
            "render_receipt",
            "render_consumer_welcome",
            "render_order_reminder",
            "render_auto_recurring_order_created",
            "render_order_modified",
        )
        renderers = [getattr(_renderers, name) for name in names]
        renderers.append(_renderers_verzenden.render_order_ingepakt)
        for renderer in renderers:
            with self.subTest(renderer=renderer.__name__):
                query = MagicMock()
                query.get.return_value = SimpleNamespace(tenant_id=2)
                query.prefetch_related.return_value = query
                with (
                    patch.object(Order.objects, "select_related", return_value=query),
                    patch.object(CustomerAccount.objects, "select_related", return_value=query),
                    patch("django.template.loader.render_to_string") as render,
                ):
                    with self.assertRaisesRegex(MailgunPermanent, "tenant mismatch"):
                        renderer(1, {"order_id": 10, "account_id": 20, "schedule_id": 30})
                    render.assert_not_called()

    def test_staff_password_forgot_weigert_andere_tenant_voor_rendering(self) -> None:
        # De medewerker wordt binnen de tenant gezocht; komt er toch een rij van een
        # andere tenant terug, dan stopt de tweede toets vóór token en rendering.
        query = MagicMock()
        query.filter.return_value.first.return_value = SimpleNamespace(tenant_id=2)
        with (
            patch.object(TenantStaff.objects, "select_related", return_value=query),
            patch("django.template.loader.render_to_string") as render,
        ):
            with self.assertRaisesRegex(MailgunPermanent, "tenant mismatch"):
                _renderers_staff.render_staff_password_forgot(1, {"staff_id": 10})
            render.assert_not_called()
        self.assertEqual(query.filter.call_args.kwargs, {"tenant_id": 1, "pk": 10})
