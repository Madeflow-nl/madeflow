"""Checkout met "Vaste bestelling" voor een klant met 100% korting (13 nov 2026).

Het checkout-pad: de klant zonder rekening-vinkje rekent zijn bestelling van nul
euro af en kiest "Vaste bestelling" zonder incasso. De herhaling gaat meteen aan,
op rekening. Incasso kiezen weigert de service (fail-closed vangnet).

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from api.tests._base import OrderCreateEndpointTestBase
from orders.services.webshop_checkout import CheckoutValidationError, place_webshop_order
from payments.models import DirectDebitMandate
from products.models import ProductOption
from recurring_orders.models import INTENT_STATUS_ACTIVATED, OrderSchedule
from recurring_orders.services.self_start import REASON_NIET_GRATIS, REASON_NIETS_TE_BETALEN


class NulklantCheckoutTests(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            user=User.objects.create(username="nul-checkout"),
            customer=self.existing_customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
            discount_includes_options=True,
        )
        self.existing_customer.price_category = self.retail
        self.existing_customer.save(update_fields=["price_category"])
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])

    def _data(self, **intent: Any) -> dict[str, Any]:
        data = self._pickup_order_data()
        pickup_date = date.fromisoformat(data["pickup_date"])
        data["pickup_date"] = pickup_date
        data["payment_method"] = "mollie"
        data["recurring_intent"] = {
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": pickup_date + timedelta(days=7),
            "payment_method": "",
            **intent,
        }
        return data

    def _place(self, data: dict[str, Any]) -> Any:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=self.account,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_nulklant_zonder_rekening_krijgt_meteen_een_vaste_bestelling_op_rekening(
        self, mock_payment: Any
    ) -> None:
        result = self._place(self._data())

        self.assertEqual(result.order.total, Decimal("0.00"))
        intent = result.order.recurring_checkout_intent
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        schedule = OrderSchedule.objects.get(template_order=result.order)
        self.assertTrue(schedule.is_active)
        assert schedule.template is not None
        self.assertEqual(schedule.template.payment_method, "on_account")
        self.assertFalse(DirectDebitMandate.objects.for_tenant(self.tenant).exists())
        mock_payment.return_value.create_payment.assert_not_called()

    def test_nulklant_die_incasso_kiest_wordt_geweigerd(self) -> None:
        data = self._data(payment_method="direct_debit", direct_debit_consent=True)
        with patch(
            "recurring_orders.services.mandate.direct_debit_tenant_refusal_reason",
            return_value=None,
        ):
            with self.assertRaisesMessage(CheckoutValidationError, REASON_NIETS_TE_BETALEN):
                self._place(data)
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())

    def test_nulklant_kan_geen_betaalwijze_per_keer_vastleggen(self) -> None:
        with self.assertRaises(CheckoutValidationError):
            self._place(self._data(payment_method="mollie"))
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())

    def _met_optie_met_meerprijs(self, data: dict[str, Any]) -> dict[str, Any]:
        """Een optie van 0,50 die de korting niet raakt (`discount_includes_options` uit)."""
        self.account.discount_includes_options = False
        self.account.save(update_fields=["discount_includes_options"])
        optie = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        data["lines"] = [{**data["lines"][0], "selected_option_ids": [optie.pk]}]
        data["payment_method"] = "cod"
        return data

    def test_optie_met_meerprijs_is_bij_volle_korting_gratis_en_loopt_op_rekening(self) -> None:
        """Gratis is gratis: ook zonder optie-vinkje kost de optie bij 100% niets."""
        data = self._met_optie_met_meerprijs(self._data())
        result = self._place(data)
        self.assertEqual(result.order.total, Decimal("0.00"))
        schedule = OrderSchedule.objects.get(template_order=result.order)
        assert schedule.template is not None
        self.assertEqual(schedule.template.payment_method, "on_account")

    def test_optie_met_meerprijs_met_incasso_komt_door_de_bedragtoets(self) -> None:
        """Bij een bedrag is incasso de weg; de toets na het rekenen laat hem door."""
        from orders.services.webshop_checkout import _toets_nulpad_na_rekenen

        order = MagicMock(fulfilment_type="pickup", customer=self.existing_customer)
        with patch(
            "recurring_orders.services.mandate_overview.build_order_overview",
            return_value=MagicMock(total=Decimal("0.55")),
        ):
            _toets_nulpad_na_rekenen(order, {"payment_method": "direct_debit"}, self.account)
            with self.assertRaisesMessage(CheckoutValidationError, REASON_NIET_GRATIS):
                _toets_nulpad_na_rekenen(order, {"payment_method": ""}, self.account)

    def test_gewone_klant_zonder_rekening_kan_zonder_incasso_niet(self) -> None:
        """Regressie: de oude 403 blijft voor wie wel iets betaalt."""
        self.account.discount_percentage = Decimal("10.00")
        self.account.save(update_fields=["discount_percentage"])
        with self.assertRaisesMessage(
            CheckoutValidationError, "Klantaccount mag geen herhaalbestelling starten."
        ):
            self._place(self._data())
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())
