"""De bestellingen bij een factuur via ``factuur_orders`` (aanvullende factuur, COMMIT_1)."""

from __future__ import annotations

from decimal import Decimal

from django.db.models import ProtectedError

from core.models import Tenant
from orders.models import Invoice
from orders.services.factuur_orders import factuur_orders, origineel
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_invoice_service import InvoiceServiceTestBase


class FactuurOrdersTest(InvoiceServiceTestBase):
    def _losse_factuur(self, nummer: str, **extra: object) -> Invoice:
        bron = Invoice.objects.get(pk=self.factuur.pk)
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=nummer,
            invoice_date=bron.invoice_date,
            due_date=bron.due_date,
            total_excl_vat=Decimal("4.59"),
            total_vat=Decimal("0.41"),
            total_incl_vat=Decimal("5.00"),
            line_items=[],
            **extra,
        )

    def setUp(self) -> None:
        super().setUp()
        self.order = self._create_order_with_lines()
        self.factuur = create_invoice_for_order(self.order, tenant=self.tenant)

    def test_gewone_factuur_geeft_eigen_bestelling(self) -> None:
        self.assertEqual(factuur_orders(self.factuur), [self.order])
        self.assertEqual(origineel(self.factuur), self.factuur)
        self.assertFalse(self.factuur.is_aanvulling)

    def test_aanvulling_geeft_bestelling_van_het_origineel(self) -> None:
        aanvulling = self._losse_factuur("TST-AANV-1", aanvulling_op=self.factuur)
        self.assertTrue(aanvulling.is_aanvulling)
        self.assertEqual(factuur_orders(aanvulling), [self.order])
        self.assertEqual(origineel(aanvulling), self.factuur)
        self.assertEqual(list(self.factuur.aanvullingen.all()), [aanvulling])

    def test_creditfactuur_geeft_bestelling_van_het_origineel(self) -> None:
        credit = self._losse_factuur("TST-CN-1", is_credit_note=True, credit_for=self.factuur)
        self.assertEqual(factuur_orders(credit), [self.order])
        self.assertEqual(origineel(credit), self.factuur)

    def test_losse_factuur_zonder_bestelling_geeft_niets(self) -> None:
        self.assertEqual(factuur_orders(self._losse_factuur("TST-LOS-1")), [])

    def test_origineel_met_aanvulling_kan_niet_weg(self) -> None:
        self._losse_factuur("TST-AANV-2", aanvulling_op=self.factuur)
        self.order.invoice = None
        self.order.save(update_fields=["invoice"])
        with self.assertRaises(ProtectedError):
            self.factuur.delete()

    def test_andere_tenant_levert_geen_bestellingen(self) -> None:
        ander = Tenant.objects.create(name="Andere bakker", slug="andere-bakker-fo")
        vreemd = self._losse_factuur("TST-VREEMD-1", aanvulling_op=self.factuur)
        Invoice.objects.filter(pk=vreemd.pk).update(tenant=ander)
        vreemd.refresh_from_db()
        self.assertEqual(factuur_orders(vreemd), [])
