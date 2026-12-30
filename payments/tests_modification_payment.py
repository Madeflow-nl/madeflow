"""Tests voor `payments/services_modification.py` (COMMIT_13).

Mollie-integratie wordt gemockt; geen echte API-calls.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from payments.models import Payment, TenantPaymentSettings
from products.models import Product, ProductPrice


class ModificationPaymentTestBase(MadeFlowTestCase):
    """Setup voor alle modification-payment tests."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("17.50"),
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=self.location,
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.58"),
            tax_rate=Decimal("0.0900"),
        )
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        from orders.services.order_create import _calculate_line_prices
        from pricing.utils import price_excl_to_incl

        _, self.line.total_price, self.line.total_tax = _calculate_line_prices(
            self.line.unit_price,
            self.line.quantity,
            self.vat_laag.rate,
            True,
        )
        self.line.unit_price_incl = price_excl_to_incl(self.line.unit_price, self.vat_laag.rate)
        self.line.save()
        self.order.recalculate_totals()
        # De bestelling zelf is betaald: alleen dan is een bijbetaling aan de orde.
        Payment.objects.create(order=self.order, amount=self.order.total, status="paid")
        # Tenant-payment-settings: min €5,00 (default via signal)
        self.payment_settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)


class CalculateDiffDiscountTests(ModificationPaymentTestBase):
    """COMMIT_3: `_calculate_diff` schat nieuwe producten met de klantkorting,
    zodat de Mollie-drempel matcht met wat `add_order_line` straks rekent."""

    def _product2(self) -> Product:
        product2 = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            sku="TRT001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=product2, category=self.price_category, price=Decimal("5.00")
        )
        return product2

    def _give_discount(self, pct: Decimal) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        user = User.objects.create(username="mod-disc@klant.nl", email="mod-disc@klant.nl")
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, discount_percentage=pct
        )

    def test_calculate_diff_applies_discount_to_new_product(self) -> None:
        from payments.services_modification import _calculate_diff

        product2 = self._product2()
        self._give_discount(Decimal("20"))
        # De bestelling is met de korting geplaatst: het brood staat op 3.50-20%=2.80.
        # Alleen dan krijgt een nieuw product bij wijzigen ook de korting (Wilma, 26 nov
        # 2026); het bestaande totaal komt uit de regelsnapshot en blijft gelijk.
        self.order.lines.filter(product=self.product).update(unit_price=Decimal("2.80"))
        # Nieuw product2 2x(5.00-20%=4.00)=8.00 excl, 8.72 incl btw.
        diff = _calculate_diff(self.order, [(self.product.id, 5), (product2.id, 2)])
        self.assertEqual(diff, Decimal("8.72"))

    def test_calculate_diff_gastbestelling_zonder_korting(self) -> None:
        from payments.services_modification import _calculate_diff

        product2 = self._product2()
        self._give_discount(Decimal("20"))
        # Brood staat op de volle 3.50: als gast besteld, dus geen korting op product2.
        diff = _calculate_diff(self.order, [(self.product.id, 5), (product2.id, 2)])
        self.assertEqual(diff, Decimal("10.90"))

    def test_calculate_diff_no_account_full_price(self) -> None:
        from payments.services_modification import _calculate_diff

        product2 = self._product2()
        # Geen account: product2 2x5.00=10.00, diff = 27.50 - 17.50 = 10.00.
        diff = _calculate_diff(self.order, [(self.product.id, 5), (product2.id, 2)])
        self.assertEqual(diff, Decimal("10.90"))


class CreateModificationPaymentTests(ModificationPaymentTestBase):
    """`create_modification_payment` beslist Mollie of direct."""

    def test_create_modification_payment_below_threshold_no_mollie(self) -> None:
        """Diff onder grens: directe edit, geen Mollie-payment, geen pending velden."""
        from payments.services_modification import create_modification_payment

        # Diff = 1 brood erbij = €3,50, onder grens €5,00
        new_lines = [(self.product.id, 6)]
        order, redirect_url = create_modification_payment(self.order, new_lines)

        self.assertIsNone(redirect_url)
        order.refresh_from_db()
        self.assertIsNone(order.pending_payment_id)
        self.assertIsNone(order.pending_modification_data)
        # Lines zijn DIRECT gemuteerd
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 6)

    @patch("payments.services.PaymentService")
    def test_zero_delta_modification_no_mollie(self, mock_service_class: MagicMock) -> None:
        """EUR 0-delta (of minder): directe edit, geen create_payment-aanroep.

        PLAN_NULEURO_ORDER_HARDENING COMMIT_4: de bestaande `diff <= 0`-tak fangt
        een EUR 0-bijbetaling al af (geen onbetaalbare Mollie). Deze test borgt dat.
        """
        from payments.services_modification import create_modification_payment

        # Minder producten (5 -> 4): diff negatief, geen bijbetaling.
        new_lines = [(self.product.id, 4)]
        order, redirect_url = create_modification_payment(self.order, new_lines)

        self.assertIsNone(redirect_url)
        mock_service_class.assert_not_called()
        order.refresh_from_db()
        self.assertIsNone(order.pending_payment_id)
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 4)

    @patch("payments.services.PaymentService")
    def test_create_modification_payment_above_threshold_creates_mollie_payment(
        self, mock_service_class: MagicMock
    ) -> None:
        """Diff boven grens: Mollie-payment + pending velden gevuld.

        Regressie-guard: Mollie moet het VERSCHIL afrekenen, niet de volledige
        order-total. Anders betaalt een klant het oorspronkelijke bedrag nogmaals.
        """
        from payments.services_modification import create_modification_payment

        # Mock Mollie response
        mock_payment = MagicMock(mollie_payment_id="tr_TEST123")
        mock_service = MagicMock()
        mock_service.create_payment.return_value = (mock_payment, "https://mollie.test/checkout")
        mock_service_class.return_value = mock_service

        # Diff = 3 broden erbij = €10,50, boven grens €5,00
        new_lines = [(self.product.id, 8)]
        order, redirect_url = create_modification_payment(self.order, new_lines)

        self.assertEqual(redirect_url, "https://mollie.test/checkout")
        order.refresh_from_db()
        self.assertEqual(order.pending_payment_id, "tr_TEST123")
        self.assertIsNotNone(order.pending_modification_data)
        self.assertIsNotNone(order.pending_modification_expires_at)
        # Lines zijn NIET gemuteerd nog
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 5)

        # KERN: Mollie krijgt het verschil (€10,50), niet de volledige order-total.
        mock_service.create_payment.assert_called_once()
        call_kwargs = mock_service.create_payment.call_args.kwargs
        self.assertEqual(call_kwargs["amount"], Decimal("11.46"))
        self.assertIn("Bijbetaling", call_kwargs["description"])
        # En het opgeslagen diff_amount klopt numeriek met wat afgerekend wordt.
        pending = order.pending_modification_data
        assert pending is not None
        self.assertEqual(Decimal(pending["diff_amount"]), Decimal("11.46"))

    def test_klant_kan_geen_tweede_wijziging_tijdens_pending(self) -> None:
        """Bij actieve pending: tweede modification raised."""
        from payments.services_modification import create_modification_payment

        # Zet pending state
        self.order.pending_payment_id = "tr_TEST_EARLIER"
        self.order.pending_modification_data = {"lines": [(self.product.id, 7)]}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )

        with self.assertRaises(ValueError):
            create_modification_payment(self.order, [(self.product.id, 8)])


class WebhookPromotionTests(ModificationPaymentTestBase):
    """Mollie-webhook promote/rollback bij modifications."""

    def _setup_pending(self) -> str:
        """Zet de order in pending-modification-state, return mollie_payment_id."""
        mollie_id = "tr_PENDING_TEST"
        self.order.pending_payment_id = mollie_id
        self.order.pending_modification_data = {
            "lines": [(self.product.id, 8)],
            "diff_amount": "10.50",
        }
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        Payment.objects.create(
            order=self.order,
            mollie_payment_id=mollie_id,
            amount=Decimal("10.50"),
            status="pending",
        )
        return mollie_id

    def test_webhook_success_promotes_pending_to_actual(self) -> None:
        """Bij Mollie-paid: pending data wordt naar werkelijke regels gepromoveerd."""
        from payments.services_modification import promote_pending_modification

        self._setup_pending()
        promote_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
        self.assertIsNone(self.order.pending_modification_data)
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 8)

    def test_webhook_failed_rolls_back_pending(self) -> None:
        """Bij Mollie-failed: pending velden gewist, regels ongewijzigd."""
        from payments.services_modification import rollback_pending_modification

        self._setup_pending()
        rollback_pending_modification(self.order, reason="failed")

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
        self.assertIsNone(self.order.pending_modification_data)
        # Lines ongewijzigd
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 5)

    def test_webhook_expired_rolls_back_pending(self) -> None:
        """Bij Mollie-expired: zelfde rollback-pad."""
        from payments.services_modification import rollback_pending_modification

        self._setup_pending()
        rollback_pending_modification(self.order, reason="expired")

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)

    def test_duplicate_webhook_idempotent(self) -> None:
        """Tweede aanroep van promote (na al gepromoveerd) is no-op."""
        from payments.services_modification import promote_pending_modification

        self._setup_pending()
        promote_pending_modification(self.order)
        # Tweede call: pending al gewist, function returnt zonder fout
        promote_pending_modification(self.order)

        self.order.refresh_from_db()
        # Lines NIET dubbel gemuteerd
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 8)


class CleanupCommandTests(ModificationPaymentTestBase):
    """Scheduled command rolt expired pending terug."""

    def test_cleanup_expired_pending_modifications_command(self) -> None:
        """Order met expires_at in verleden wordt gewist."""
        from io import StringIO

        from django.core.management import call_command

        # Order met pending dat al verlopen is
        self.order.pending_payment_id = "tr_EXPIRED"
        self.order.pending_modification_data = {"lines": [(self.product.id, 8)]}
        self.order.pending_modification_expires_at = timezone.now() - timedelta(minutes=5)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )

        out = StringIO()
        call_command("cleanup_expired_pending_modifications", stdout=out)

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)


class CanEditBlocksPendingTests(ModificationPaymentTestBase):
    """OrderEditService.can_edit blokkeert wijzigingen tijdens pending."""

    def test_can_edit_blocks_when_pending_modification_active(self) -> None:
        from orders.services.order_edit import OrderEditService

        self.order.pending_payment_id = "tr_BLOCKING"
        self.order.pending_modification_data = {"lines": [(self.product.id, 8)]}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )

        self.assertFalse(OrderEditService.can_edit(self.order))
