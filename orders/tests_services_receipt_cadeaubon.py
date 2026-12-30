"""De bonmail draagt de code van een verkochte cadeaubon; de gewone boncontext niet."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from orders.services.receipt import build_receipt_context, build_receipt_mail_context
from vouchers.services.issuance import vouchers_for_order
from vouchers.tests_hulp import maak_bonproduct, maak_product, verkoop, zet_bonnen_aan


class BonmailCadeaubonTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        bon = maak_bonproduct(self.tenant, self.price_category, "25.00")
        coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        self.order = verkoop(self.tenant, [{"product_id": bon.pk, "quantity": 2}]).order
        self.gewoon = verkoop(self.tenant, [{"product_id": coupe.pk, "quantity": 1}]).order
        self.codes = [b.code for b in vouchers_for_order(self.order)]

    def test_bonmail_bevat_per_verkochte_bon_de_code_en_het_bedrag(self) -> None:
        context = build_receipt_mail_context(self.order)
        self.assertEqual([b["code"] for b in context["cadeaubonnen"]], self.codes)
        self.assertEqual(context["cadeaubonnen"][0]["bedrag"], "25,00")
        self.assertEqual(context["order_number"], self.order.order_number)

    def test_gewone_boncontext_bevat_geen_codes(self) -> None:
        """De bedankpagina en de geprinte klantbon gebruiken deze context: geen code daar."""
        context = build_receipt_context(self.order)
        self.assertNotIn("cadeaubonnen", context)
        self.assertNotIn(self.codes[0], str(context))

    def test_bonmail_van_een_verkoop_zonder_bon_heeft_een_lege_lijst(self) -> None:
        self.assertEqual(build_receipt_mail_context(self.gewoon)["cadeaubonnen"], [])

    def test_bakkerij_zonder_cadeaubonnen_krijgt_een_lege_lijst(self) -> None:
        self.tenant.gift_vouchers_enabled = False
        self.tenant.save(update_fields=["gift_vouchers_enabled"])
        self.order.refresh_from_db()
        self.assertEqual(build_receipt_mail_context(self.order)["cadeaubonnen"], [])
