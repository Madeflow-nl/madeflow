"""Retourlabel betalen via een eigen labelbestelling (COMMIT_26a, besluit 1a)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine, Retour, RetourStatus
from orders.services.order_payment_confirm import _finalize_paid_order
from orders.services.pakbon_batch import pakbon_orders_voor_dag
from orders.services.retour_label import (
    LabelbetalingGeweigerd,
    is_labelorder,
    na_labelbetaling,
    start_labelbetaling,
)
from orders.tests_retour_helpers import maak_heen_zending
from products.models import Product

LINK = "orders.services.retour_label.create_order_payment_link"


class RetourLabelBasis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("8"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="completed",
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=Decimal("8"),
            total_price=Decimal("8"),
        )
        self.retour = Retour.objects.create(tenant=self.tenant, order=self.order, reden="x")
        maak_heen_zending(self.tenant, self.order)


class RetourLabelTests(RetourLabelBasis):
    def test_labelorder_met_server_prijs_en_idempotent(self) -> None:
        with patch(LINK, return_value="https://mollie.test/pl_1") as link:
            url = start_labelbetaling(self.retour)
            tweede = start_labelbetaling(self.retour)
        self.assertEqual((url, tweede), ("https://mollie.test/pl_1", "https://mollie.test/pl_1"))
        self.retour.refresh_from_db()
        labelorder = self.retour.labelorder
        assert labelorder is not None
        self.assertEqual(
            Order.objects.for_tenant(self.tenant).filter(label_voor_retour__isnull=False).count(), 1
        )
        self.assertEqual(labelorder.total, Decimal("8.95"))
        self.assertEqual((labelorder.status, labelorder.shipping_method), ("pending", ""))
        self.assertIsNone(labelorder.delivery_date)
        regel = labelorder.lines.get()
        assert regel.product is not None
        self.assertTrue(regel.product.is_shipping_fee)
        self.assertEqual(regel.product.shipping_kind, "retourlabel")
        self.assertEqual(link.call_count, 2)
        self.assertTrue(is_labelorder(labelorder))
        self.assertFalse(is_labelorder(self.order))

    def test_geen_betaalverzoek_bij_gratis_of_verder(self) -> None:
        for velden in ({"gratis": True}, {"status": RetourStatus.BETAALD}):
            update: dict[str, object] = {"gratis": False, "status": RetourStatus.AANGEMELD}
            update.update(velden)
            Retour.objects.filter(pk=self.retour.pk).update(**update)
            self.retour.refresh_from_db()
            with self.subTest(velden=velden), patch(LINK) as link:
                with self.assertRaises(LabelbetalingGeweigerd):
                    start_labelbetaling(self.retour)
            link.assert_not_called()

    def test_geen_link_is_nette_fout(self) -> None:
        with (
            patch(LINK, return_value=None),
            self.assertRaisesMessage(LabelbetalingGeweigerd, "Betalen lukt nu niet"),
        ):
            start_labelbetaling(self.retour)

    def test_betaald_stil_en_retour_betaald(self) -> None:
        with patch(LINK, return_value="https://mollie.test/pl_1"):
            start_labelbetaling(self.retour)
        self.retour.refresh_from_db()
        labelorder = self.retour.labelorder
        assert labelorder is not None
        from payments.models import Payment

        Payment.objects.create(
            order=labelorder, amount=labelorder.total, status="paid", method="mollie"
        )
        with (
            patch(
                "orders.services.order_status.OrderStatusService._send_processing_emails"
            ) as mail,
            patch("integrations.tasks.maak_retourlabel_taak.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            _finalize_paid_order(labelorder)
        mail.assert_not_called()
        delay.assert_called_once_with(self.tenant.pk, self.retour.pk)
        labelorder.refresh_from_db()
        self.retour.refresh_from_db()
        self.assertEqual(labelorder.status, "processing")
        self.assertEqual(self.retour.status, RetourStatus.BETAALD)
        self.assertIsNone(labelorder.invoice)
        # Tweede webhook: niets meer.
        self.assertEqual(na_labelbetaling(labelorder).status, RetourStatus.BETAALD)  # type: ignore[union-attr]
        # Geen pakbon voor de labelbestelling.
        self.assertNotIn(
            labelorder, list(pakbon_orders_voor_dag(self.tenant, timezone.localdate()))
        )

    def test_gewone_order_betaald_houdt_bevestiging(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="pending", payment_method="mollie")
        self.order.refresh_from_db()
        from payments.models import Payment

        Payment.objects.create(
            order=self.order, amount=self.order.total, status="paid", method="mollie"
        )
        with patch(
            "orders.services.order_status.OrderStatusService._send_processing_emails"
        ) as mail:
            _finalize_paid_order(self.order)
        mail.assert_called_once()

    def test_na_labelbetaling_andere_tenant_raakt_niets(self) -> None:
        vreemd = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            order_date=timezone.now(),
            total=Decimal("1"),
        )
        self.assertIsNone(na_labelbetaling(vreemd))
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.AANGEMELD)


class BetaalRetourlabelTests(RetourLabelBasis):
    def test_via_token_en_tenant(self) -> None:
        from orders.services.retour_aanmelden import OrderNietGevonden
        from orders.services.retour_betalen import betaal_retourlabel

        token = self.order.set_tracking_token()
        self.order.save()
        with patch(LINK, return_value="https://mollie.test/pl") as link:
            self.assertEqual(
                betaal_retourlabel(self.tenant, token, self.retour.pk), "https://mollie.test/pl"
            )
        self.assertEqual(
            link.call_args.kwargs["terug_pad"], f"/bestelling/{self.order.tracking_token}/"
        )
        for tenant, retour_id in ((self.other_tenant, self.retour.pk), (self.tenant, 999999)):
            with self.subTest(tenant=tenant.pk), self.assertRaises(OrderNietGevonden):
                betaal_retourlabel(tenant, token, retour_id)


class LabelorderVerlooptTests(RetourLabelBasis):
    def test_verlopen_labelorder_stil_en_nieuwe_link(self) -> None:
        from datetime import timedelta

        from django.core.management import call_command

        with patch(LINK, return_value="https://mollie.test/pl_1"):
            start_labelbetaling(self.retour)
        self.retour.refresh_from_db()
        oud = self.retour.labelorder
        assert oud is not None
        Order.objects.filter(pk=oud.pk).update(created_at=timezone.now() - timedelta(days=30))
        from core.models import Tenant

        Tenant.objects.filter(pk=self.tenant.pk).update(is_demo=False)
        with patch("orders.services.order_status.OrderStatusService._send_cancelled_email") as mail:
            call_command("cancel_expired_orders")
        mail.assert_not_called()
        oud.refresh_from_db()
        self.assertEqual(oud.status, "cancelled")
        with patch(LINK, return_value="https://mollie.test/pl_2") as link:
            url = start_labelbetaling(self.retour)
        self.assertEqual(url, "https://mollie.test/pl_2")
        self.retour.refresh_from_db()
        self.assertNotEqual(self.retour.labelorder, oud)
        self.assertEqual(link.call_args.args[0], self.retour.labelorder)


class LabelbetalingPoortTests(RetourLabelBasis):
    def test_niet_betalen_als_koppeling_uit_staat(self) -> None:
        from integrations.models import VervoerderKoppeling

        VervoerderKoppeling.objects.for_tenant(self.tenant).update(is_active=False)
        with patch(LINK) as link, self.assertRaisesMessage(LabelbetalingGeweigerd, "kan nu niet"):
            start_labelbetaling(self.retour)
        link.assert_not_called()
