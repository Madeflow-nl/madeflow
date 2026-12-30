"""``webshop_capacity_payload``: alleen namen uit het eigen mandje, nooit een crash.

De endpoint-kant (echte cap-motor via ``/api/orders/``) staat in
``api/tests/test_webshop_order_capaciteit.py``.
"""

from __future__ import annotations

import datetime
import json
from decimal import Decimal
from typing import Any

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.services.capacity_error import CapacityProblem
from orders.services.capacity_webshop import webshop_capacity_payload
from products.models import DoughPool, DoughPoolMember, Product, VatCategory

DAG = datetime.date(2026, 5, 13)
POTNAAM = "Wit basisdeeg"


class WebshopCapacityPayloadTests(MadeFlowTestCase):
    """De helper zelf: alleen namen uit het eigen mandje, nooit een crash."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )

    def _probleem(self, product_id: int, **extra: Any) -> CapacityProblem:
        velden: dict[str, Any] = {
            "product_id": product_id,
            "product_name": "Intern",
            "requested": 2,
            "available": 0,
            "fulfilment_date": DAG,
        }
        velden.update(extra)
        return CapacityProblem(**velden)

    def test_andere_tenant_levert_nooit_een_naam(self) -> None:
        ander = Tenant.objects.create(name="Andere bakker", slug="andere-uitverkocht")
        vreemd = Product.objects.create(
            tenant=ander,
            name="Geheim brood",
            is_active=True,
            vat_category=VatCategory.objects.create(
                tenant=ander, name="Laag", slug="laag-ander", rate=Decimal("9")
            ),
        )
        payload = webshop_capacity_payload(
            [self._probleem(vreemd.pk)], [{"product_id": vreemd.pk}], self.tenant
        )
        self.assertEqual(payload[0]["soort"], "algemeen")
        self.assertEqual(payload[0]["producten"], [])
        self.assertNotIn("Geheim", json.dumps(payload))

    def test_probleem_zonder_mandje_product_is_algemeen(self) -> None:
        payload = webshop_capacity_payload(
            [self._probleem(999_999)], [{"product_id": self.brood.pk}], self.tenant
        )
        self.assertEqual(payload[0]["soort"], "algemeen")
        self.assertEqual(payload[0]["producten"], [])

    def test_onbekende_pot_is_algemeen(self) -> None:
        payload = webshop_capacity_payload(
            [self._probleem(self.brood.pk, pool_id=999_999, pool_name="X")],
            [{"product_id": self.brood.pk}],
            self.tenant,
        )
        self.assertEqual(payload[0]["soort"], "algemeen")

    def test_variant_in_mandje_bij_probleem_op_de_familie(self) -> None:
        """De cap telt per familie; de klant ziet de variant uit zijn eigen mandje."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood groot",
            parent=self.brood,
            variant_name="groot",
            is_active=True,
            vat_category=self.vat_laag,
        )
        payload = webshop_capacity_payload(
            [self._probleem(self.brood.pk)], [{"product_id": variant.pk}], self.tenant
        )
        self.assertEqual(payload[0]["producten"], [{"id": variant.pk, "naam": "Brood groot"}])

    def test_zelfde_product_twee_regels_een_keer_genoemd(self) -> None:
        regels = [{"product_id": self.brood.pk}, {"product_id": self.brood.pk}]
        payload = webshop_capacity_payload([self._probleem(self.brood.pk)], regels, self.tenant)
        self.assertEqual(len(payload[0]["producten"]), 1)  # type: ignore[arg-type]

    def test_query_budget_met_pot(self) -> None:
        pot = DoughPool.objects.create(name=POTNAAM, tenant=self.tenant, bake_schedule={})
        DoughPoolMember.objects.create(
            pool=pot, product=self.brood, tenant=self.tenant, manual_dough_grams=Decimal("1")
        )
        with self.assertNumQueries(2):
            payload = webshop_capacity_payload(
                [self._probleem(self.brood.pk, pool_id=pot.pk, pool_name=POTNAAM)],
                [{"product_id": self.brood.pk}],
                self.tenant,
            )
        self.assertEqual(payload[0]["soort"], "samen")
