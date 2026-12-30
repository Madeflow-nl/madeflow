"""Korting op de Bestelling-tab en een actiecode vooraf toetsen aan de kassa."""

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
from core.test_base import MadeFlowTestCase
from kassa.services.checkout import checkout_counter_sale, place_order_for_later
from kassa.services.kassa_korting import KassaKorting, KortingError
from kassa.services.kassa_korting_quote import (
    STATUS_AL_GEBRUIKT,
    kassa_mandje_incl,
    quote_kassa_code,
)
from kassa.tests_korting_verkooppaden import _code, _kassier
from orders.models import ManualDiscount, PickupLocation
from products.models import PriceCategory
from promotions.models import PromoCode
from promotions.services.quote import (
    PROMO_USED,
    STATUS_APPLIED,
    STATUS_BELOW_THRESHOLD,
    STATUS_UNKNOWN,
)


class BestellingKortingTests(MadeFlowTestCase):
    kassa_host: str
    product: Any
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        _kassier(self, "kassabestel")
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.customer.email = "anne@example.com"
        self.customer.save(update_fields=["email"])

    def _data(
        self, korting: KassaKorting | None = None
    ) -> tuple[dict[str, Any], KassaKorting | None]:
        data: dict[str, Any] = {
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "new_customer_name": "",
            "new_customer_email": "",
            "new_customer_phone": "",
            "fulfilment_type": "pickup",
            "pickup_date": timezone.localdate() + timedelta(days=2),
            "pickup_location": self.location.pk,
            "pickup_time_start": "",
            "delivery_date": None,
            "address_1": "",
            "postcode": "",
            "city": "",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "payment": "later",
            "idempotency_key": uuid4(),
        }
        return data, korting

    def _bestel(self, korting: KassaKorting | None) -> Any:
        data, korting = self._data(korting)
        return place_order_for_later(
            tenant=self.tenant, data=data, actor=self.cashier, korting=korting
        ).order

    def test_handmatige_korting_op_een_bestelling(self) -> None:
        order = self._bestel(KassaKorting("pct", Decimal("10")))
        self.assertEqual(order.total, Decimal("9.00"))
        self.assertEqual(ManualDiscount.objects.get(order=order).given_by, self.cashier)

    def test_code_telt_op_het_adres_van_de_klant(self) -> None:
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("2.00"))
        order = self._bestel(KassaKorting("code", code="KASSATEST"))
        self.assertEqual(order.total, Decimal("8.00"))
        self.assertEqual(order.promo_redemption.email, "anne@example.com")
        with self.assertRaisesMessage(KortingError, PROMO_USED):
            self._bestel(KassaKorting("code", code="KASSATEST"))

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_place_order_view_neemt_korting_mee(self) -> None:
        client = Client()
        client.login(username="kassabestel", password="pw")  # noqa: S106
        data, _ = self._data()
        payload = {
            **data,
            "pickup_date": data["pickup_date"].isoformat(),
            "idempotency_key": str(data["idempotency_key"]),
            "korting": {"soort": "eur", "waarde": "1.50"},
        }
        resp = client.post(
            "/api/place-order/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(ManualDiscount.objects.filter(amount_incl=Decimal("1.50")).exists())


@override_settings(ALLOWED_HOSTS=["*"])
class KassaQuoteTests(MadeFlowTestCase):
    kassa_host: str
    product: Any
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.client_kassa = _kassier(self, "kassaquote")
        PriceCategory.objects.filter(pk=self.price_category.pk).update(slug="retail")

    def _quote(self, client: Client | None = None, **body: Any) -> Any:
        payload = {"lines": [{"product_id": self.product.pk, "quantity": 2}], **body}
        return (client or self.client_kassa).post(
            "/api/korting/quote/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_toegepast_onbekend_en_onder_drempel(self) -> None:
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("2.00"))
        _code(
            self,
            "DREMPEL",
            PromoCode.KIND_EUR,
            discount_amount=Decimal("2.00"),
            min_amount_incl=Decimal("25"),
        )
        body = self._quote(code="kassatest").json()
        self.assertEqual((body["status"], body["discount"]), (STATUS_APPLIED, "2.00"))
        self.assertEqual(self._quote(code="NIETS").json()["status"], STATUS_UNKNOWN)
        drempel = self._quote(code="DREMPEL").json()
        self.assertEqual(
            (drempel["status"], drempel["shortfall"]), (STATUS_BELOW_THRESHOLD, "15.00")
        )

    def test_sats_geldt_alleen_bij_bitcoin(self) -> None:
        _code(self, "SATS", PromoCode.KIND_SATS, discount_sats=2100)
        self.assertFalse(self._quote(code="SATS", payment_method="contant").json()["applies"])

    def test_al_gebruikt_met_email(self) -> None:
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("1.00"))
        checkout_counter_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 1}],
            method="contant",
            idempotency_key=uuid4(),
            korting=KassaKorting("code", code="KASSATEST", email="anne@example.com"),
        )
        body = self._quote(code="KASSATEST", email="Anne@example.com").json()
        self.assertEqual((body["status"], body["message"]), (STATUS_AL_GEBRUIKT, PROMO_USED))
        self.assertEqual(self._quote(code="KASSATEST").json()["status"], STATUS_APPLIED)

    def test_diversen_telt_mee_in_het_mandje(self) -> None:
        lines = [
            {"product_id": self.product.pk, "quantity": 2},
            {"free_amount": Decimal("2.50"), "quantity": 2},
        ]
        self.assertEqual(
            kassa_mandje_incl(self.tenant, lines, self.price_category), Decimal("15.00")
        )
        _code(self, "PROCENT", PromoCode.KIND_PCT, discount_percentage=Decimal("10"))
        quote = quote_kassa_code(self.tenant, code="PROCENT", lines=lines, payment_method="contant")
        self.assertEqual(quote.discount_incl, Decimal("1.50"))

    def test_andere_bakkerij_en_rollen(self) -> None:
        ander = Tenant.objects.create(name="Andere bakker", slug="andere-bakker-quote")
        PromoCode.objects.create(
            tenant=ander,
            code="VANANDER",
            kind=PromoCode.KIND_EUR,
            discount_amount=Decimal("1"),
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=1),
            is_active=True,
        )
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.assertEqual(self._quote(code="VANANDER").json()["status"], STATUS_UNKNOWN)
        User.objects.create_user(username="geenrol", password="pw")  # noqa: S106
        zonder = Client()
        zonder.login(username="geenrol", password="pw")  # noqa: S106
        self.assertEqual(self._quote(client=zonder, code="VANANDER").status_code, 403)
        self.assertEqual(self._quote(code="").status_code, 400)
