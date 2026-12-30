"""Tests voor de backoffice-buitendeur van een vrije regel (COMMIT_8).

De backoffice gebruikt dezelfde gedeelde service als de kassa, maar met een
andere binding: het bedrag volgt de order (`display_incl_vat`) en er is GEEN
plafond. Deze tests dekken de buitendeur (`_parse_lines`/`_free_line_input` +
de order-create-view); de service zelf (tarief, tenant, audit, ledger-snapshot)
is gedekt in `tests_services_free_line.py`.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.http import HttpResponse
from django.urls import reverse

from core.test_base import MadeFlowTestCase
from orders.models import FreeLinePreset, Order
from orders.views.order_create import _free_line_input, _optional_int, _parse_lines
from products.models import PriceCategory


class ParseLinesFreeAmountTests(MadeFlowTestCase):
    """`_parse_lines` mapt een vrije-regel-JSON naar een OrderLineInput zonder plafond."""

    def test_free_line_follows_order_incl_when_b2c(self) -> None:
        """display_incl_vat=True -> incl_vat=True; bedrag/preset/omschrijving overgenomen."""
        lines = _parse_lines(
            json.dumps([{"free_amount": "2.50", "preset_id": 7, "description": "Statiegeld"}]),
            display_incl_vat=True,
        )
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertIsNone(line.product_id)
        self.assertEqual(line.free_amount, Decimal("2.50"))
        self.assertTrue(line.incl_vat)
        self.assertEqual(line.preset_id, 7)
        self.assertEqual(line.description, "Statiegeld")
        self.assertEqual(line.quantity, 1)

    def test_free_line_follows_order_excl_when_b2b(self) -> None:
        """display_incl_vat=False (B2B) -> het ingetikte bedrag is excl."""
        lines = _parse_lines(
            json.dumps([{"free_amount": "10.00", "vat_category_id": 3}]),
            display_incl_vat=False,
        )
        self.assertFalse(lines[0].incl_vat)
        self.assertEqual(lines[0].vat_category_id, 3)
        self.assertIsNone(lines[0].preset_id)

    def test_free_line_has_no_amount_cap(self) -> None:
        """Backoffice is onbegrensd: er wordt nooit een plafond meegegeven."""
        line = _free_line_input({"free_amount": "9999.99", "preset_id": 1}, display_incl_vat=True)
        self.assertIsNone(line.amount_cap)

    def test_both_product_and_free_amount_passes_product_id_for_service_xor(self) -> None:
        """Een line met product_id EN free_amount houdt product_id zodat de service-XOR weigert."""
        line = _free_line_input(
            {"product_id": 42, "free_amount": "2.50", "preset_id": 1}, display_incl_vat=True
        )
        self.assertEqual(line.product_id, 42)
        self.assertEqual(line.free_amount, Decimal("2.50"))

    def test_unreadable_amount_falls_back_to_zero(self) -> None:
        """Een onleesbaar bedrag wordt 0 (de service weigert <= 0 met nette melding)."""
        line = _free_line_input({"free_amount": "abc", "preset_id": 1}, display_incl_vat=True)
        self.assertEqual(line.free_amount, Decimal("0"))

    def test_quantity_is_honored(self) -> None:
        lines = _parse_lines(
            json.dumps([{"free_amount": "2.50", "preset_id": 1, "quantity": 4}]),
            display_incl_vat=True,
        )
        self.assertEqual(lines[0].quantity, 4)

    def test_product_line_unchanged(self) -> None:
        """Een gewone productregel blijft een productregel (free_amount=None)."""
        lines = _parse_lines(
            json.dumps([{"product_id": 5, "quantity": 2, "selected_option_ids": [9]}]),
            display_incl_vat=True,
        )
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].product_id, 5)
        self.assertEqual(lines[0].quantity, 2)
        self.assertEqual(lines[0].selected_option_ids, [9])
        self.assertIsNone(lines[0].free_amount)

    def test_empty_json_returns_empty(self) -> None:
        self.assertEqual(_parse_lines(""), [])
        self.assertEqual(_parse_lines("not json", display_incl_vat=True), [])

    def test_optional_int_maps_empty_to_none(self) -> None:
        self.assertIsNone(_optional_int(None))
        self.assertIsNone(_optional_int(0))
        self.assertIsNone(_optional_int(""))
        self.assertEqual(_optional_int("7"), 7)


class BackofficeFreeLineViewTests(MadeFlowTestCase):
    """De order-create-view maakt een order met een vrije regel via de gedeelde service."""

    def setUp(self) -> None:
        super().setUp()
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )
        # B2C: de retail-categorie van self.customer toont incl.
        self.price_category.display_incl_vat = True
        self.price_category.save(update_fields=["display_incl_vat"])

    def _post_free_line(self, customer_pk: int, free_amount: str = "2.50") -> HttpResponse:
        resp = self.client.post(
            reverse("orders:create"),
            data={
                "fulfilment_type": "counter",
                "customer_type": "existing",
                "existing_customer": customer_pk,
                "order_lines_json": json.dumps(
                    [
                        {
                            "free_amount": free_amount,
                            "preset_id": self.preset.pk,
                            "description": "Statiegeld",
                        }
                    ]
                ),
                "payment_method": "cod",
            },
        )
        return resp  # type: ignore[return-value]

    def test_get_context_feeds_presets_vat_and_incl_map(self) -> None:
        """De UI-read-feed (COMMIT_9): de GET levert presets, BTW-categorieen en de incl-map."""
        resp = self.client.get(reverse("orders:create"))
        self.assertEqual(resp.status_code, 200)
        presets = resp.context["free_line_presets_data"]
        self.assertEqual([p["name"] for p in presets], ["Statiegeld"])
        self.assertTrue(resp.context["vat_categories_data"])  # tenant heeft BTW-categorieen
        self.assertTrue(resp.context["price_category_incl_data"]["retail"])  # retail = incl (B2C)

    def test_counter_order_with_free_line_is_created_b2c(self) -> None:
        """B2C: het ingetikte bedrag is incl; order-totaal == bedrag, regel product-loos."""
        resp = self._post_free_line(self.customer.pk)
        self.assertEqual(resp.status_code, 302)
        order = Order.objects.for_tenant(self.tenant).get()
        line = order.lines.get()
        self.assertIsNone(line.product)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(line.tax_rate, Decimal("0.09"))
        self.assertEqual(line.unit_price_incl, Decimal("2.50"))
        self.assertEqual(order.total_incl_vat, Decimal("2.50"))

    def test_free_line_follows_excl_for_b2b_customer(self) -> None:
        """B2B (display_incl_vat=False): het bedrag gaat als EXCL de order in."""
        wholesale, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="wholesale",
            defaults={"name": "Wholesale", "display_incl_vat": False},
        )
        b2b_customer = self.customer
        b2b_customer.price_category = wholesale
        b2b_customer.save(update_fields=["price_category"])

        resp = self._post_free_line(b2b_customer.pk, free_amount="10.00")
        self.assertEqual(resp.status_code, 302)
        line = Order.objects.for_tenant(self.tenant).get().lines.get()
        self.assertEqual(line.total_price, Decimal("10.00"))  # excl ongewijzigd = volgde excl
        self.assertIsNone(line.unit_price_incl)  # B2B: geen incl-snapshot
        self.assertEqual(line.tax_rate, Decimal("0.09"))

    def test_unknown_preset_is_rejected_no_order_created(self) -> None:
        """Fail-closed: een onbekende preset weigert (service-vangnet) zonder order."""
        resp = self.client.post(
            reverse("orders:create"),
            data={
                "fulfilment_type": "counter",
                "customer_type": "existing",
                "existing_customer": self.customer.pk,
                "order_lines_json": json.dumps([{"free_amount": "2.50", "preset_id": 999999}]),
                "payment_method": "cod",
            },
        )
        self.assertEqual(resp.status_code, 200)  # re-render met foutmelding
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)
