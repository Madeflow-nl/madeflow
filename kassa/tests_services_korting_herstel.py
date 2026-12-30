"""Koude blik op PLAN_KASSA_ACTIECODES: de vijf herstelde gaten blijven dicht."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa import tests_qr
from kassa.services.afhaal_korting import KORTING_AFHAAL_GEEN, zet_korting_op_afhaalorder
from kassa.services.checkout import place_order_for_later, start_qr_sale
from kassa.services.kassa_korting import KassaKorting, KortingError, prepare_kassa_korting
from kassa.services.kassa_korting_quote import quote_kassa_code
from kassa.tests_korting_verkooppaden import _code, _kassier
from orders.models import Order, PickupLocation
from orders.services.order_status import OrderStatusService
from pricing.utils import incl_to_excl
from products.models import PriceCategory, ProductPrice
from promotions.models import PromoCode, PromoRedemption
from promotions.services.policy import order_has_promo_discount


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class KortingHerstelTests(MadeFlowTestCase):
    kassa_host: str
    product: Any
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        _kassier(self, "kassaherstel")  # product 5,00 incl.
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )

    def _qr(self, mock_cls: MagicMock, key: Any, korting: KassaKorting) -> Order:
        client = MagicMock()
        betaling = tests_qr._mollie_create_mock()
        betaling.id = f"tr_kassa_{uuid4().hex[:10]}"  # elke start een eigen Mollie-id
        client.payments.create.return_value = betaling
        mock_cls.return_value = client
        return start_qr_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 2}],
            idempotency_key=key,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            korting=korting,
        ).order

    def _bestel(self, korting: KassaKorting | None, **extra: Any) -> Order:
        data: dict[str, Any] = {
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "fulfilment_type": "pickup",
            "pickup_date": timezone.localdate() + timedelta(days=1),
            "pickup_location": self.location.pk,
            "pickup_time_start": "",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "payment": "later",
            "idempotency_key": uuid4(),
            **extra,
        }
        return place_order_for_later(tenant=self.tenant, data=data, korting=korting).order

    @patch("payments.services.MollieClient")
    def test_mislukte_kassabetaling_geeft_de_waardebon_vrij(self, mock_cls: MagicMock) -> None:
        _code(self, "TESTBON1", PromoCode.KIND_EUR, discount_amount=Decimal("2"), max_uses=1)
        bon = KassaKorting("code", code="TESTBON1")
        eerste = self._qr(mock_cls, uuid4(), bon)
        OrderStatusService().transition(eerste, "failed", via="system", reason="test")
        self.assertIsNotNone(PromoRedemption.objects.get(order=eerste).released_at)
        tweede = self._qr(mock_cls, uuid4(), bon)
        self.assertEqual(tweede.total, Decimal("8.00"))

    @patch("payments.services.MollieClient")
    def test_herhaalde_qr_start_toetst_de_code_niet_opnieuw(self, mock_cls: MagicMock) -> None:
        _code(self, "TESTBON1", PromoCode.KIND_EUR, discount_amount=Decimal("2"), max_uses=1)
        key = uuid4()
        bon = KassaKorting("code", code="TESTBON1")
        eerste = self._qr(mock_cls, key, bon)
        self.assertEqual(self._qr(mock_cls, key, bon).pk, eerste.pk)

    def test_quote_rekent_met_de_prijs_van_de_klant(self) -> None:
        horeca = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca")
        ProductPrice.objects.create(
            product=self.product,
            category=horeca,
            price=incl_to_excl(Decimal("4.00"), self.vat_laag.rate),
        )
        self.customer.price_category = horeca
        self.customer.save(update_fields=["price_category"])
        _code(self, "PROCENT", PromoCode.KIND_PCT, discount_percentage=Decimal("10"))
        lines = [{"product_id": self.product.pk, "quantity": 2}]
        quote = quote_kassa_code(
            self.tenant,
            code="PROCENT",
            lines=lines,
            payment_method="cod",
            customer_id=self.customer.pk,
        )
        order = self._bestel(KassaKorting("code", code="PROCENT"))
        self.assertEqual(quote.discount_incl, Decimal("0.80"))
        self.assertEqual(order.total, Decimal("7.20"))
        with self.assertRaises(ValueError):
            quote_kassa_code(
                self.tenant, code="PROCENT", lines=lines, payment_method=None, customer_id=999999
            )

    def test_handmatige_korting_telt_als_korting_voor_de_grendels(self) -> None:
        order = self._bestel(KassaKorting("eur", Decimal("1")))
        self.assertTrue(order_has_promo_discount(order))
        self.assertFalse(order_has_promo_discount(self._bestel(None)))

    def test_afhalen_code_onder_drempel_weigert_zonder_verbruik(self) -> None:
        _code(
            self,
            "DREMPEL",
            PromoCode.KIND_EUR,
            discount_amount=Decimal("2"),
            min_amount_incl=Decimal("50"),
        )
        order = self._bestel(None)
        with self.assertRaisesMessage(KortingError, KORTING_AFHAAL_GEEN):
            zet_korting_op_afhaalorder(
                tenant=self.tenant,
                order_id=order.pk,
                korting=KassaKorting("code", code="DREMPEL"),
                user=self.cashier,
            )
        self.assertFalse(PromoRedemption.objects.exists())
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("10.00"))

    def test_prepare_blijft_ongewijzigd_voor_een_lege_korting(self) -> None:
        self.assertIsNone(prepare_kassa_korting(self.tenant, None, payment_method="mollie").promo)
