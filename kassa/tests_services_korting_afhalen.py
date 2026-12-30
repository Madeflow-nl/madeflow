"""Korting of actiecode op een onbetaalde afhaal-order aan de balie (besluit 6)."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from kassa.services.afhaal_korting import (
    KORTING_AFHAAL_BETAALD,
    KORTING_AFHAAL_CODE_SOORT,
    AfhaalOnbekend,
    zet_korting_op_afhaalorder,
)
from kassa.services.checkout import place_order_for_later
from kassa.services.kassa_korting import (
    KORTING_AL_GEGEVEN,
    KassaKorting,
    KortingError,
    met_klantmail,
)
from kassa.tests_korting_verkooppaden import _code, _kassier
from orders.models import ManualDiscount, Order, PickupLocation
from payments.models import Payment
from promotions.models import PromoCode


@override_settings(ALLOWED_HOSTS=["*"])
class AfhaalKortingTests(FrozenTimeMixin, MadeFlowTestCase):
    # Vaste klok: de afhaalorder is voor "morgen", en op zondag valt die op de echte klok
    # buiten de weeklijst (22 november 2026).
    kassa_host: str
    product: Any
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "kassaafhaal")
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.customer.email = "anne@example.com"
        self.customer.save(update_fields=["email"])

    def _afhaalorder(self, payment: str = "later") -> Order:
        data: dict[str, Any] = {
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "new_customer_name": "",
            "new_customer_email": "",
            "new_customer_phone": "",
            "fulfilment_type": "pickup",
            "pickup_date": timezone.localdate() + timedelta(days=1),
            "pickup_location": self.location.pk,
            "pickup_time_start": "",
            "delivery_date": None,
            "address_1": "",
            "postcode": "",
            "city": "",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "payment": payment,
            "idempotency_key": uuid4(),
        }
        order = place_order_for_later(tenant=self.tenant, data=data, actor=self.cashier).order
        self.assertEqual(order.total, Decimal("10.00"))
        return order

    def _zet(self, order: Order, korting: KassaKorting) -> dict[str, Any]:
        return zet_korting_op_afhaalorder(
            tenant=self.tenant, order_id=order.pk, korting=korting, user=self.cashier
        )

    def test_handmatige_korting_op_onbetaalde_order(self) -> None:
        order = self._afhaalorder()
        result = self._zet(order, KassaKorting("pct", Decimal("10")))
        self.assertEqual((result["new_total"], result["openstaand_saldo"]), ("9.00", "9.00"))
        self.assertEqual(ManualDiscount.objects.get(order=order).amount_incl, Decimal("1.00"))

    def test_euro_code_op_onbetaalde_order(self) -> None:
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("2.50"))
        order = self._afhaalorder()
        result = self._zet(order, KassaKorting("code", code="kassatest"))
        self.assertEqual(result["new_total"], "7.50")
        order.refresh_from_db()
        self.assertEqual(order.promo_redemption.email, "anne@example.com")

    def test_betaalde_order_krijgt_geen_korting(self) -> None:
        order = self._afhaalorder(payment="contant")
        with self.assertRaisesMessage(KortingError, KORTING_AFHAAL_BETAALD):
            self._zet(order, KassaKorting("eur", Decimal("1")))

    def test_lopende_betaling_blokkeert(self) -> None:
        order = self._afhaalorder()
        Payment.objects.create(order=order, amount=order.total, status="pending", method="mollie")
        with self.assertRaisesMessage(KortingError, KORTING_AFHAAL_BETAALD):
            self._zet(order, KassaKorting("eur", Decimal("1")))

    def test_tweede_korting_geweigerd(self) -> None:
        order = self._afhaalorder()
        self._zet(order, KassaKorting("eur", Decimal("1")))
        with self.assertRaisesMessage(KortingError, KORTING_AL_GEGEVEN):
            self._zet(order, KassaKorting("pct", Decimal("5")))

    def test_cadeaucode_kan_niet_op_afhaalorder(self) -> None:
        _code(self, "CADEAU", PromoCode.KIND_PRODUCT, reward_product=self.product)
        order = self._afhaalorder()
        with self.assertRaisesMessage(KortingError, KORTING_AFHAAL_CODE_SOORT):
            self._zet(order, KassaKorting("code", code="CADEAU"))

    def test_order_van_andere_bakkerij_onbekend(self) -> None:
        ander = Tenant.objects.create(name="Andere bakker", slug="andere-bakker-afhaal")
        order = self._afhaalorder()
        with self.assertRaises(AfhaalOnbekend):
            zet_korting_op_afhaalorder(
                tenant=ander,
                order_id=order.pk,
                korting=KassaKorting("eur", Decimal("1")),
                user=None,
            )

    def test_met_klantmail(self) -> None:
        code = KassaKorting("code", code="X")
        self.assertEqual(met_klantmail(code, self.customer).email, "anne@example.com")  # type: ignore[union-attr]
        eigen = KassaKorting("code", code="X", email="b@example.com")
        self.assertEqual(met_klantmail(eigen, self.customer), eigen)
        systeem = Customer(
            tenant=self.tenant, name="Toonbank", email="t@example.com", is_system=True
        )
        self.assertEqual(met_klantmail(code, systeem), code)
        self.assertIsNone(met_klantmail(None, self.customer))

    def _post(self, body: dict[str, Any]) -> Any:
        return self.kassa.post(
            "/api/pickup/korting/",
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_view_en_daarna_afrekenen_met_nieuw_totaal(self) -> None:
        order = self._afhaalorder()
        resp = self._post({"order_id": order.pk, "korting": {"soort": "eur", "waarde": "3.00"}})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["new_total"], "7.00")
        oud = self.kassa.post(
            "/api/pickup/settle/",
            data=json.dumps(
                {
                    "order_id": order.pk,
                    "action": "settle_and_pickup",
                    "method": "contant",
                    "expected_total": "10.00",
                }
            ),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertNotEqual(oud.status_code, 200)
        nieuw = self.kassa.post(
            "/api/pickup/settle/",
            data=json.dumps(
                {
                    "order_id": order.pk,
                    "action": "settle_and_pickup",
                    "method": "contant",
                    "expected_total": "7.00",
                }
            ),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(nieuw.status_code, 200, nieuw.content)
        self.assertEqual(Payment.objects.get(order=order, status="paid").amount, Decimal("7.00"))
        self.assertEqual(
            self._post(
                {"order_id": 999999, "korting": {"soort": "eur", "waarde": "1"}}
            ).status_code,
            404,
        )
        self.assertEqual(
            self._post(
                {"order_id": order.pk, "korting": {"soort": "eur", "waarde": "1"}}
            ).status_code,
            400,
        )

    def test_zonder_rol_403(self) -> None:
        order = self._afhaalorder()
        User.objects.create_user(username="geenrolafhaal", password="pw")  # noqa: S106
        zonder = Client()
        zonder.login(username="geenrolafhaal", password="pw")  # noqa: S106
        resp = zonder.post(
            "/api/pickup/korting/",
            data=json.dumps({"order_id": order.pk, "korting": {"soort": "eur", "waarde": "1"}}),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 403)

    def test_orderlijst_meldt_heeft_korting(self) -> None:
        order = self._afhaalorder()

        def lijst() -> dict[str, Any]:
            # Eigen datumvenster: het standaardvenster loopt tot en met zondag, dus op zondag
            # viel de order van morgen eruit en faalde de test.
            dag = (timezone.localdate() + timedelta(days=1)).isoformat()
            resp = self.kassa.get(
                f"/orders/api/list/?tab=all&limit=50&from={dag}&to={dag}",
                HTTP_HOST=self.kassa_host,
            )
            self.assertEqual(resp.status_code, 200, resp.content)
            data = resp.json()
            items = data.get("orders") or data.get("items") or data.get("results") or []
            return next(item for item in items if item["id"] == order.pk)

        self.assertFalse(lijst()["heeft_korting"])
        self._zet(order, KassaKorting("eur", Decimal("1")))
        self.assertTrue(lijst()["heeft_korting"])
