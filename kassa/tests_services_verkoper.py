"""De bestelling onthoudt wie en welk toestel afrekende (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT)."""

from __future__ import annotations

from uuid import uuid4

from django.contrib.auth.models import AnonymousUser, User

from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.checkout import checkout_counter_sale
from kassa.services.verkoper import markeer_verkoper
from kassa.tests_korting_verkooppaden import _kassier
from orders.models import Order
from products.models import Product


class VerkoperTests(MadeFlowTestCase):
    product: Product

    def setUp(self) -> None:
        super().setUp()
        _kassier(self, "verkoper")
        self.balie = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="h", label="Balie 1"
        )

    def _verkoop(
        self, actor: User | None = None, apparaat: KassaTrustedDevice | None = None
    ) -> Order:
        return checkout_counter_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 1}],
            method="contant",
            idempotency_key=uuid4(),
            actor=actor,
            apparaat=apparaat,
        ).order

    def test_afrekenen_legt_medewerker_en_toestel_vast(self) -> None:
        order = self._verkoop(actor=self.user, apparaat=self.balie)
        order.refresh_from_db()
        self.assertEqual((order.kassa_medewerker, order.kassa_toestel_naam), (self.user, "Balie 1"))

    def test_zonder_medewerker_of_toestel_blijft_het_leeg(self) -> None:
        order = self._verkoop()
        markeer_verkoper(order, AnonymousUser(), None)
        order.refresh_from_db()
        self.assertEqual((order.kassa_medewerker, order.kassa_toestel_naam), (None, ""))
