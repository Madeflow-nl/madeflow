"""Tests voor de per-betaalmethode gesplitste dagomzet-debet (Fix 1).

De dagomzet-debet wordt gesplitst: Mollie -> Tussenrekening Mollie (`1300`),
aan de balie voldaan (`contant`/`pin`) -> kasboek (`kas`). De sleutel komt uit de
betaalde Payment, niet uit `order.payment_method`: dat laatste zegt alleen wat de
klant bij het bestellen koos. De split is regel-gebaseerd zodat de som van de
debet-regels exact gelijk is aan `total_incl_vat` (balans), ook bij afrondingsruis
tussen `order.total` en het regel-incl.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from payments.models import Payment
from products.models import Product, ProductCategory


class DailyRevenueDebetSplitTests(MadeFlowTestCase):
    """De Moneybird/Exact-payload splitst de debet per betaalmethode."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", ledger_category="8001"
        )
        self.product.categories.add(category)
        self.target_date = date(2026, 3, 15)

    def _create_order(self, payment_method: str, total: Decimal = Decimal("7.63")) -> Order:
        order_dt = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=order_dt,
            # Geld-binnen-dag (COMMIT_4): cod/contant/pin selecteren op completed_at.
            completed_at=order_dt,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=total,
            total_tax=Decimal("0.63"),
            payment_method=payment_method,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _export_for_mix(self) -> dict[str, object]:
        """Maak een dagomzet met 1 Mollie-order + 1 aan de balie contant voldane order."""
        self._create_order("mollie")
        aan_de_balie = self._create_order("cod")
        Payment.objects.create(
            order=aan_de_balie, amount=Decimal("7.63"), status="paid", method="contant"
        )
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        return results[0].to_export_dict()

    @staticmethod
    def _moneybird_config(*, with_kas: bool = True) -> MagicMock:
        mapping = {"1300": "mb-1300", "8001": "mb-omzet", "1600": "mb-btw"}
        if with_kas:
            mapping["kas"] = "mb-kas"
        config = MagicMock()
        config.credentials = {
            "access_token": "test",
            "administration_id": "123",
            "ledger_accounts_mapping": mapping,
        }
        return config

    # --- Moneybird ---

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_moneybird_splits_debet_by_payment_method(
        self, mock_req: MagicMock, mock_headers: MagicMock
    ) -> None:
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        # Idempotentie-lookup (leeg -> geen match) dan POST.
        lookup = MagicMock(status_code=200)
        lookup.json.return_value = []
        post = MagicMock(status_code=201)
        post.json.return_value = {"id": "mb-1"}
        mock_req.side_effect = [lookup, post]

        push_daily_revenue(self._moneybird_config(), self._export_for_mix())

        payload = mock_req.call_args.args[3]
        entries = payload["general_journal_document"]["general_journal_document_entries_attributes"]
        debets = {e["ledger_account_id"]: Decimal(e["debit"]) for e in entries if e["debit"] != "0"}
        assert debets["mb-1300"] == Decimal("7.63")
        assert debets["mb-kas"] == Decimal("7.63")

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_moneybird_contant_without_kas_mapping_raises(
        self, mock_req: MagicMock, mock_headers: MagicMock
    ) -> None:
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        with self.assertRaises(AccountingSyncError):
            push_daily_revenue(self._moneybird_config(with_kas=False), self._export_for_mix())
        # Fail-closed: de raise valt VOOR de HTTP-call, geen halve boeking.
        mock_req.assert_not_called()

    # --- Balans ---

    def test_payment_split_is_line_based_not_order_total(self) -> None:
        """`order.total` mag per cent afwijken; de split komt uit het regel-incl."""
        # order.total = 7.62, maar regel-incl = 7.00 + 0.63 = 7.63 (een cent ruis)
        order = self._create_order("cod", total=Decimal("7.62"))
        Payment.objects.create(order=order, amount=Decimal("7.62"), status="paid", method="contant")
        dr = generate_daily_revenue(self.tenant, self.target_date)[0]

        split = {p["method"]: Decimal(p["amount"]) for p in dr.payment_breakdown}
        assert split["contant"] == Decimal("7.63")  # regel-incl, niet order.total
        assert sum(split.values()) == dr.total_incl_vat

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_moneybird_debet_sum_equals_total_incl(
        self, mock_req: MagicMock, mock_headers: MagicMock
    ) -> None:
        """Som van de debet-regels == `total_incl_vat`, ook bij afrondingsruis."""
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        # Idempotentie-lookup (leeg -> geen match) dan POST.
        lookup = MagicMock(status_code=200)
        lookup.json.return_value = []
        post = MagicMock(status_code=201)
        post.json.return_value = {"id": "mb-1"}
        mock_req.side_effect = [lookup, post]

        self._create_order("mollie", total=Decimal("7.61"))
        aan_de_balie = self._create_order("cod", total=Decimal("7.62"))
        Payment.objects.create(
            order=aan_de_balie, amount=Decimal("7.62"), status="paid", method="contant"
        )
        dr = generate_daily_revenue(self.tenant, self.target_date)[0]
        push_daily_revenue(self._moneybird_config(), dr.to_export_dict())

        payload = mock_req.call_args.args[3]
        entries = payload["general_journal_document"]["general_journal_document_entries_attributes"]
        debet_sum = sum(Decimal(e["debit"]) for e in entries if e["debit"] != "0")
        assert debet_sum == dr.total_incl_vat
