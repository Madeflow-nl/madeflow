"""Aanvullende factuur voor wat na de factuur bij een bestelling kwam (COMMIT_2).

Aanleiding KRS-2026-3007 (dec 2026): bijbestellingen na de factuur stonden op geen
factuur en niet in de dagomzet. Alle gegevens hieronder zijn verzonnen.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.exceptions import InvoiceValidationError
from orders.models import Invoice, Order, OrderLine
from orders.services.aanvullende_factuur import (
    maak_aanvullende_factuur,
    markeer_aanvulling_voldaan,
    te_factureren_verschil,
)
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_invoice_service import InvoiceServiceTestBase
from payments.models import Payment
from products.models import Product

LINK = "orders.services.invoice_email.create_invoice_payment_link"


class AanvullendeFactuurBasis(InvoiceServiceTestBase):
    """Gefactureerde bestelling (brood) met hulpjes; zonder eigen tests."""

    def setUp(self) -> None:
        super().setUp()
        self.stol = Product.objects.create(
            tenant=self.tenant, name="Stol", sku="ST01", is_active=True, vat_category=self.vat_laag
        )
        # Brood 2 x 5,00 excl (10,90 incl) uit de basis.
        self.order = self._create_order_with_lines(payment_method="ideal")
        self.factuur = create_invoice_for_order(self.order, tenant=self.tenant)
        self.order.refresh_from_db()

    def _regel(self, order: Order, product: Product, aantal: int, excl: str, btw: str) -> None:
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal(excl) / aantal,
            total_price=Decimal(excl),
            total_tax=Decimal(btw),
            tax_rate=Decimal("0.0900"),
        )

    def _zet_brood(self, aantal: int) -> None:
        regel = self.order.lines.get(product=self.product)
        regel.quantity = aantal
        regel.total_price = Decimal("5.00") * aantal
        regel.total_tax = (Decimal("0.45") * aantal).quantize(Decimal("0.01"))
        regel.save()

    def _betaal_order(self, bedrag: str, mollie_id: str | None) -> None:
        Payment.objects.create(
            order=self.order,
            amount=Decimal(bedrag),
            status="paid",
            method="ideal" if mollie_id else "contant",
            mollie_payment_id=mollie_id,
            paid_at=timezone.now(),
        )

    def _bijbetaling(self, bedrag: str, mollie_id: str | None = "tr_bij") -> None:
        Payment.objects.create(
            order=self.order,
            amount=Decimal(bedrag),
            status="paid",
            method="ideal",
            purpose=Payment.PURPOSE_MODIFICATION,
            mollie_payment_id=mollie_id,
            paid_at=timezone.now(),
        )


@patch(LINK)
class AanvullendeFactuurTest(AanvullendeFactuurBasis):
    def test_nieuw_product_wordt_aanvulling_op_het_origineel(self, _link: MagicMock) -> None:
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertEqual(aanvulling.aanvulling_op, self.factuur)
        self.assertEqual(aanvulling.total_incl_vat, Decimal("11.00"))
        self.assertEqual([r["product_name"] for r in aanvulling.line_items], ["Stol"])
        self.assertNotEqual(aanvulling.invoice_number, self.factuur.invoice_number)
        self.assertEqual(aanvulling.recipient_snapshot, self.factuur.recipient_snapshot)
        self.order.refresh_from_db()
        self.assertEqual(self.order.invoice_id, self.factuur.pk)

    def test_verhoging_bestaand_product_factureert_alleen_de_extra_stuks(
        self, _link: MagicMock
    ) -> None:
        self._zet_brood(3)
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertEqual(aanvulling.line_items[0]["quantity"], 1)
        self.assertEqual(aanvulling.total_incl_vat, Decimal("5.45"))

    def test_tweede_aanvulling_telt_de_eerste_mee(self, _link: MagicMock) -> None:
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        maak_aanvullende_factuur(self.order)
        self._zet_brood(3)
        tweede = maak_aanvullende_factuur(self.order)
        assert tweede is not None
        self.assertEqual([r["product_name"] for r in tweede.line_items], ["Brood"])
        self.assertEqual(self.factuur.aanvullingen.count(), 2)

    def test_tweemaal_aanroepen_geeft_een_factuur(self, _link: MagicMock) -> None:
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        self.assertIsNotNone(maak_aanvullende_factuur(self.order))
        self.assertIsNone(maak_aanvullende_factuur(self.order))
        self.assertEqual(self.factuur.aanvullingen.count(), 1)

    def test_creditfactuur_verandert_het_verschil_niet(self, _link: MagicMock) -> None:
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="CN-TST-1",
            invoice_date=self.factuur.invoice_date,
            due_date=self.factuur.due_date,
            total_excl_vat=Decimal("-5.00"),
            total_vat=Decimal("-0.45"),
            total_incl_vat=Decimal("-5.45"),
            line_items=[dict(self.factuur.line_items[0], quantity=1)],
            is_credit_note=True,
            credit_for=self.factuur,
        )
        self.assertIsNone(te_factureren_verschil(self.order))

    def test_verlaging_of_niets_nieuws_geeft_geen_factuur(self, _link: MagicMock) -> None:
        self.assertIsNone(maak_aanvullende_factuur(self.order))
        self._zet_brood(1)
        self.assertIsNone(maak_aanvullende_factuur(self.order))
        self.assertEqual(Invoice.objects.filter(aanvulling_op=self.factuur).count(), 0)

    def test_prijswijziging_telt_bestaande_regel_niet_als_nieuw(self, _link: MagicMock) -> None:
        regel = self.order.lines.get(product=self.product)
        regel.unit_price = Decimal("6.00")
        regel.total_price = Decimal("12.00")
        regel.total_tax = Decimal("1.08")
        regel.save()
        self.assertIsNone(te_factureren_verschil(self.order))

    def test_betaald_als_bijbetaling_het_dekt(self, _link: MagicMock) -> None:
        self._betaal_order("10.90", "tr_order")
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        self._bijbetaling("11.00")
        with patch("orders.services.accounting_payment_sync.flag_payment_pending") as vlag:
            aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertTrue(aanvulling.is_paid)
        vlag.assert_called_once()

    def test_bijbetaling_telt_maar_een_keer(self, link: MagicMock) -> None:
        self._betaal_order("10.90", "tr_order")
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        self._bijbetaling("11.00")
        eerste = maak_aanvullende_factuur(self.order)
        assert eerste is not None and eerste.is_paid
        self._zet_brood(3)
        with self.captureOnCommitCallbacks(execute=True):
            tweede = maak_aanvullende_factuur(self.order)
        assert tweede is not None
        self.assertFalse(tweede.is_paid)
        link.assert_called_once()

    def test_betaling_van_het_origineel_dekt_de_aanvulling_niet(self, _link: MagicMock) -> None:
        self._betaal_order("10.90", "tr_order")
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertFalse(aanvulling.is_paid)

    def test_later_aan_de_toonbank_betaald_zet_de_aanvulling_op_betaald(
        self, _link: MagicMock
    ) -> None:
        self._betaal_order("10.90", "tr_order")
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertFalse(markeer_aanvulling_voldaan(aanvulling))
        self._betaal_order("11.00", None)
        self.assertTrue(markeer_aanvulling_voldaan(aanvulling))
        aanvulling.refresh_from_db()
        self.assertTrue(aanvulling.is_paid)

    def test_contante_bijbetaling_dekt_maar_vlagt_geen_boeking(self, _link: MagicMock) -> None:
        self._betaal_order("10.90", "tr_order")
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        self._bijbetaling("11.00", mollie_id=None)
        with patch("orders.services.accounting_payment_sync.flag_payment_pending") as vlag:
            aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertTrue(aanvulling.is_paid)
        vlag.assert_not_called()

    def test_zonder_factuur_gebeurt_niets(self, _link: MagicMock) -> None:
        los = self._create_order_with_lines()
        self.assertIsNone(maak_aanvullende_factuur(los))

    def test_weigert_kopiebon(self, _link: MagicMock) -> None:
        Invoice.objects.filter(pk=self.factuur.pk).update(via_dagomzet=True)
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        with self.assertRaises(InvoiceValidationError):
            maak_aanvullende_factuur(self.order)

    def test_weigert_op_rekening(self, _link: MagicMock) -> None:
        Order.objects.filter(pk=self.order.pk).update(payment_method="on_account")
        self.order.refresh_from_db()
        with self.assertRaises(InvoiceValidationError):
            te_factureren_verschil(self.order)

    def test_weigert_factuur_voor_meer_bestellingen(self, _link: MagicMock) -> None:
        ander = self._create_order_with_lines()
        Order.objects.filter(pk=ander.pk).update(invoice=self.factuur)
        with self.assertRaises(InvoiceValidationError):
            te_factureren_verschil(self.order)

    def test_weigert_gesplitste_bestelling(self, _link: MagicMock) -> None:
        Order.objects.filter(pk=self.order.pk).update(is_split_parent=True)
        self.order.refresh_from_db()
        with self.assertRaises(InvoiceValidationError):
            te_factureren_verschil(self.order)

    def test_ruil_factureert_alleen_het_nettoverschil(self, _link: MagicMock) -> None:
        # Koude blik 19 dec, HOOG 1: 2 broden -> 1 brood + 1 stol is +5,55, niet +11,00.
        self._zet_brood(1)
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertEqual(aanvulling.total_incl_vat, Decimal("5.55"))
        regels = {r["product_name"]: r["quantity"] for r in aanvulling.line_items}
        self.assertEqual(regels, {"Stol": 1, "Brood": -1})

    def test_regel_helemaal_weg_telt_mee(self, _link: MagicMock) -> None:
        self.order.lines.filter(product=self.product).delete()
        self._regel(self.order, self.stol, 2, "20.18", "1.82")
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertEqual(aanvulling.total_incl_vat, Decimal("11.10"))

    def test_ruil_naar_lager_totaal_geeft_geen_factuur(self, _link: MagicMock) -> None:
        self.order.lines.filter(product=self.product).delete()
        self._regel(self.order, self.stol, 1, "2.00", "0.18")
        self.assertIsNone(maak_aanvullende_factuur(self.order))

    def test_na_verlaging_telt_een_latere_verhoging_netto(self, _link: MagicMock) -> None:
        self._zet_brood(1)
        self.assertIsNone(maak_aanvullende_factuur(self.order))
        self._zet_brood(3)
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        self.assertEqual(aanvulling.total_incl_vat, Decimal("5.45"))
