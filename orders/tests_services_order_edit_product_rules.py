"""Klantwijziging toetst dezelfde productregels als de checkout (BakteamROOD okt 2026, B3)."""

from __future__ import annotations

from core.constants import MAX_QUANTITY_PER_LINE
from orders.api.order_edit_serializers import OrderLineUpdateSerializer
from orders.services.order_edit import OrderEditService
from orders.services.product_rules import (
    ensure_customer_edit_allowed,
    ensure_customer_products_allowed,
)
from orders.tests_order_edit_lines_api import OrderLinesUpdateTestBase


class EditProductRulesTests(OrderLinesUpdateTestBase):
    def setUp(self) -> None:
        super().setUp()
        assert self.order.fulfilment_date is not None
        self.weekdag = self.order.fulfilment_date.isoweekday()
        self.andere_dag = self.weekdag % 7 + 1

    def _serializer(self, lines: list[dict[str, int]]) -> OrderLineUpdateSerializer:
        return OrderLineUpdateSerializer(
            data={"lines": lines}, context={"order": self.order, "tenant": self.tenant}
        )

    def _met_croissant(self, qty: int = 2) -> list[dict[str, int]]:
        return [
            {"product_id": self.product.id, "quantity": 5},
            {"product_id": self.product_b.id, "quantity": qty},
        ]

    def test_nieuw_product_niet_op_die_dag_geweigerd(self) -> None:
        self.product_b.available_days = [self.andere_dag]
        self.product_b.save(update_fields=["available_days"])
        serializer = self._serializer(self._met_croissant())
        self.assertFalse(serializer.is_valid())
        self.assertIn("Niet beschikbaar", str(serializer.errors))

    def test_vangnet_in_de_service(self) -> None:
        """Ook wie de serializer overslaat, komt er niet langs."""
        self.product_b.available_days = [self.andere_dag]
        self.product_b.save(update_fields=["available_days"])
        with self.assertRaisesMessage(ValueError, "Niet beschikbaar"):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.product.id, 5), (self.product_b.id, 2)]
            )
        self.assertFalse(self.order.lines.filter(product=self.product_b).exists())

    def test_bestaande_regel_blijft_aan_te_passen(self) -> None:
        """Een product dat al op de bestelling stond, mag de klant nog wijzigen."""
        self.product.available_days = [self.andere_dag]
        self.product.save(update_fields=["available_days"])
        serializer = self._serializer([{"product_id": self.product.id, "quantity": 2}])
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def _maak_post(self) -> None:
        self.order.shipping_method = "pakket"
        self.order.save(update_fields=["shipping_method"])

    def test_vers_brood_komt_niet_bij_op_een_postbestelling(self) -> None:
        """De kiezer laat het weg; wie hem omzeilt, strandt op dezelfde regel als de checkout."""
        self._maak_post()
        self.product_b.niet_per_post = True
        self.product_b.save(update_fields=["niet_per_post"])
        serializer = self._serializer(self._met_croissant())
        self.assertFalse(serializer.is_valid())
        self.assertIn("versturen we niet per post", str(serializer.errors))
        with self.assertRaisesMessage(ValueError, "versturen we niet per post"):
            ensure_customer_edit_allowed(self.order, [(self.product.id, 5), (self.product_b.id, 2)])

    def test_vers_brood_mag_erbij_op_een_afhaalbestelling(self) -> None:
        self.product_b.niet_per_post = True
        self.product_b.save(update_fields=["niet_per_post"])
        serializer = self._serializer(self._met_croissant())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_postbestelling_bestaande_regel_met_vers_brood_blijft_aan_te_passen(self) -> None:
        self._maak_post()
        self.product.niet_per_post = True
        self.product.save(update_fields=["niet_per_post"])
        ensure_customer_edit_allowed(self.order, [(self.product.id, 2)])

    def test_workshop_niet_mengen(self) -> None:
        self.product_b.is_boeking = True
        self.product_b.save(update_fields=["is_boeking"])
        serializer = self._serializer(self._met_croissant())
        self.assertFalse(serializer.is_valid())
        self.assertIn("workshop", str(serializer.errors))

    def test_alleen_kassa_product_komt_er_niet_bij(self) -> None:
        """M-07: de checkout weigert een alleen-kassa-product, het wijzigpad ook."""
        self.product_b.hide_from_webshop = True
        self.product_b.save(update_fields=["hide_from_webshop"])
        serializer = self._serializer(self._met_croissant())
        self.assertFalse(serializer.is_valid())
        self.assertIn("alleen aan de kassa", str(serializer.errors))
        with self.assertRaisesMessage(ValueError, "alleen aan de kassa"):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.product.id, 5), (self.product_b.id, 2)]
            )
        self.assertFalse(self.order.lines.filter(product=self.product_b).exists())

    def test_ensure_customer_products_allowed_weigert_alleen_kassa(self) -> None:
        """De regel zelf: alleen-kassa geweigerd, gewoon product en lege lijst niet."""
        ensure_customer_products_allowed(self.tenant, [], "mollie")
        ensure_customer_products_allowed(self.tenant, [self.product_b.id], "mollie")
        self.product_b.hide_from_webshop = True
        self.product_b.save(update_fields=["hide_from_webshop"])
        with self.assertRaisesMessage(ValueError, "alleen aan de kassa"):
            ensure_customer_products_allowed(self.tenant, [self.product_b.id], "mollie")

    def test_bestaande_alleen_kassa_regel_blijft_aan_te_passen(self) -> None:
        self.product.hide_from_webshop = True
        self.product.save(update_fields=["hide_from_webshop"])
        ensure_customer_edit_allowed(self.order, [(self.product.id, 2)])

    def test_service_direct(self) -> None:
        self.product_b.available_days = [self.andere_dag]
        self.product_b.save(update_fields=["available_days"])
        with self.assertRaises(ValueError):
            ensure_customer_edit_allowed(self.order, [(self.product_b.id, 1)])
        ensure_customer_edit_allowed(self.order, [(self.product.id, 1)])

    def test_betaalde_wijziging_strandt_niet_op_besteltermijn(self) -> None:
        """Na betaling (cutoff_exempt) telt de besteltermijn niet meer, de dag wel."""
        self.product_b.min_order_cutoff_days = 365
        self.product_b.save(update_fields=["min_order_cutoff_days"])
        with self.assertRaises(ValueError):
            ensure_customer_edit_allowed(self.order, [(self.product_b.id, 1)])
        ensure_customer_edit_allowed(self.order, [(self.product_b.id, 1)], cutoff_exempt=True)
        self.product_b.available_days = [self.andere_dag]
        self.product_b.save(update_fields=["available_days"])
        with self.assertRaises(ValueError):
            ensure_customer_edit_allowed(self.order, [(self.product_b.id, 1)], cutoff_exempt=True)

    def test_service_geeft_cutoff_exempt_door(self) -> None:
        self.product_b.min_order_cutoff_days = 365
        self.product_b.save(update_fields=["min_order_cutoff_days"])
        OrderEditService().update_order_lines_for_customer(
            self.order, [(self.product.id, 5), (self.product_b.id, 2)], cutoff_exempt=True
        )
        self.assertTrue(self.order.lines.filter(product=self.product_b).exists())

    def test_absurd_aantal_geweigerd(self) -> None:
        serializer = self._serializer(
            [{"product_id": self.product.id, "quantity": MAX_QUANTITY_PER_LINE + 1}]
        )
        self.assertFalse(serializer.is_valid())
