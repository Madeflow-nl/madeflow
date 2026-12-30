"""Tests for credit note service (create_credit_note)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.test import TestCase
from django.utils import timezone

from core.exceptions import InvoiceValidationError
from core.models import Tenant
from orders.models import Invoice
from orders.services.credit_note_service import create_credit_note


class CreditNoteServiceTestBase(TestCase):
    """Shared setup for credit note service tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def _create_invoice(self, **kwargs: Any) -> Invoice:
        """Create an invoice with sensible defaults."""
        defaults: dict[str, Any] = {
            "invoice_number": "MF-2026-0001",
            "tenant": self.tenant,
            "invoice_date": date.today(),
            "due_date": date.today() + timedelta(days=14),
            "total_excl_vat": Decimal("50.00"),
            "total_vat": Decimal("4.50"),
            "total_incl_vat": Decimal("54.50"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                },
                {
                    "product_name": "Croissant",
                    "quantity": 10,
                    "unit_price": "2.50",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                },
            ],
            "vat_breakdown": [
                {"rate": "0.0900", "rate_display": "9%", "base": "50.00", "amount": "4.50"}
            ],
            "recipient_snapshot": {
                "company": "Bakkerij Test",
                "person": "Jan Bakker",
                "email": "jan@bakkerij.nl",
                "phone": "06-12345678",
                "address_lines": ["Bakstraat 1", "1234 AB Broodstad"],
                "vat_id": "",
                "kvk_number": "",
            },
            # sent_at maakt status 'sent' (vereist voor credit note)
            "sent_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)


class CreditNoteHappyPathTest(CreditNoteServiceTestBase):
    """Tests for successful credit note creation."""

    def test_create_credit_note_single_correction(self) -> None:
        """Credit note voor 1 gecorrigeerde regel."""
        original = self._create_invoice()
        corrections = [{"line_index": 0, "new_quantity": 3}]

        cn = create_credit_note(original, corrections, reason="2 broden te veel")

        self.assertTrue(cn.is_credit_note)
        self.assertEqual(cn.credit_for_id, original.id)
        self.assertEqual(cn.correction_reason, "2 broden te veel")
        self.assertTrue(cn.invoice_number.startswith("CN-"))

        # 1 gecorrigeerde regel -> 1 credit line
        self.assertEqual(len(cn.line_items), 1)
        item = cn.line_items[0]
        self.assertEqual(item["product_name"], "Brood")
        self.assertEqual(item["quantity"], -2)
        self.assertEqual(item["unit_price"], "5.00")
        self.assertEqual(item["line_total"], "-10.00")
        self.assertEqual(item["line_tax"], "-0.90")

    def test_create_credit_note_multiple_corrections(self) -> None:
        """Credit note voor meerdere gecorrigeerde regels."""
        original = self._create_invoice()
        corrections = [
            {"line_index": 0, "new_quantity": 3},
            {"line_index": 1, "new_quantity": 8},
        ]

        cn = create_credit_note(original, corrections)

        self.assertEqual(len(cn.line_items), 2)
        self.assertEqual(cn.line_items[0]["quantity"], -2)
        self.assertEqual(cn.line_items[1]["quantity"], -2)

    def test_credit_note_totals_negative(self) -> None:
        """Totalen zijn negatief."""
        original = self._create_invoice()
        corrections = [{"line_index": 0, "new_quantity": 3}]

        cn = create_credit_note(original, corrections)

        # delta = 2, unit_price = 5.00, total = -10.00, tax = -0.90
        self.assertEqual(cn.total_excl_vat, Decimal("-10.00"))
        self.assertEqual(cn.total_vat, Decimal("-0.90"))
        self.assertEqual(cn.total_incl_vat, Decimal("-10.90"))

    def test_credit_note_vat_breakdown(self) -> None:
        """BTW-uitsplitsing bevat negatieve bedragen."""
        original = self._create_invoice()
        corrections = [{"line_index": 0, "new_quantity": 3}]

        cn = create_credit_note(original, corrections)

        self.assertEqual(len(cn.vat_breakdown), 1)
        self.assertEqual(cn.vat_breakdown[0]["rate"], "0.0900")
        self.assertEqual(cn.vat_breakdown[0]["base"], "-10.00")
        self.assertEqual(cn.vat_breakdown[0]["amount"], "-0.90")

    def test_credit_note_recipient_copied(self) -> None:
        """Recipient snapshot is gekopieerd van origineel."""
        original = self._create_invoice()
        corrections = [{"line_index": 0, "new_quantity": 3}]

        cn = create_credit_note(original, corrections)

        self.assertEqual(cn.recipient_snapshot, original.recipient_snapshot)

    def test_credit_note_status_refund_open(self) -> None:
        """Nieuwe creditfactuur op een onbetaalde factuur: nog terug te betalen."""
        original = self._create_invoice()
        corrections = [{"line_index": 0, "new_quantity": 3}]

        cn = create_credit_note(original, corrections)

        self.assertEqual(cn.status, "refund_open")

    def test_credit_note_number_sequential(self) -> None:
        """Opeenvolgende credit notes krijgen opeenvolgende nummers."""
        orig1 = self._create_invoice()
        orig2 = self._create_invoice(invoice_number="MF-2026-0002", sent_at=timezone.now())

        cn1 = create_credit_note(orig1, [{"line_index": 0, "new_quantity": 3}])
        cn2 = create_credit_note(orig2, [{"line_index": 0, "new_quantity": 3}])

        year = date.today().year
        self.assertEqual(cn1.invoice_number, f"CN-{year}-0001")
        self.assertEqual(cn2.invoice_number, f"CN-{year}-0002")

    def test_credit_note_full_quantity_to_zero(self) -> None:
        """Volledige creditering (new_quantity=0)."""
        original = self._create_invoice()
        corrections = [{"line_index": 0, "new_quantity": 0}]

        cn = create_credit_note(original, corrections)

        self.assertEqual(cn.line_items[0]["quantity"], -5)
        self.assertEqual(cn.total_excl_vat, Decimal("-25.00"))

    def test_credit_note_overdue_invoice(self) -> None:
        """Credit note op overdue factuur is toegestaan."""
        original = self._create_invoice(
            due_date=date.today() - timedelta(days=30),
            sent_at=timezone.now(),
        )
        self.assertEqual(original.status, "overdue")

        cn = create_credit_note(original, [{"line_index": 0, "new_quantity": 3}])
        self.assertTrue(cn.is_credit_note)


class CreditNoteValidationTest(CreditNoteServiceTestBase):
    """Tests for validation errors."""

    def test_reject_draft_invoice(self) -> None:
        """Credit note op draft factuur -> error."""
        draft = self._create_invoice(sent_at=None)
        self.assertEqual(draft.status, "draft")

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(draft, [{"line_index": 0, "new_quantity": 3}])
        self.assertIn("draft", str(ctx.exception))

    def test_paid_invoice_allowed(self) -> None:
        """Credit note op betaalde factuur mag: creditfactuur betekent geld terug."""
        paid = self._create_invoice(is_paid=True, paid_at=timezone.now())
        self.assertEqual(paid.status, "paid")

        cn = create_credit_note(paid, [{"line_index": 0, "new_quantity": 3}])
        self.assertEqual(cn.credit_for, paid)

    def test_reject_same_line_credited_twice(self) -> None:
        """Een tweede correctie op dezelfde regel boven het regelaantal wordt geweigerd."""
        original = self._create_invoice()
        create_credit_note(original, [{"line_index": 0, "new_quantity": 3}])
        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(original, [{"line_index": 0, "new_quantity": 1}])
        self.assertIn("al 2 gecrediteerd", str(ctx.exception))
        # Wat er nog over is mag wel.
        cn = create_credit_note(original, [{"line_index": 0, "new_quantity": 2}])
        self.assertEqual(cn.line_items[0]["credit_line_index"], 0)

    def test_laatste_derde_van_een_regel_ondanks_afronding(self) -> None:
        """3 stuks EUR 10,01 excl 9%: drie losse credits van 1 stuk passen (afronding)."""
        original = self._create_invoice(
            total_excl_vat=Decimal("10.01"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.91"),
            line_items=[
                {
                    "product_name": "Taart",
                    "quantity": 3,
                    "unit_price": "3.3367",
                    "tax_rate": "0.0900",
                    "line_total": "10.01",
                    "line_tax": "0.90",
                    "is_shipping": False,
                }
            ],
        )
        for stuk in (1, 2, 3):
            # Elke keer 1 stuk (3 -> 2); andere reden zodat het geen dubbele indiening is.
            create_credit_note(
                original, [{"line_index": 0, "new_quantity": 2}], reason=f"stuk {stuk}"
            )
        self.assertEqual(Invoice.objects.filter(credit_for=original).count(), 3)

    def test_reject_cumulative_credit_above_original(self) -> None:
        """Twee creditfacturen samen nooit meer dan het factuurbedrag."""
        original = self._create_invoice()
        create_credit_note(original, [{"line_index": 0, "new_quantity": 0}])
        create_credit_note(original, [{"line_index": 1, "new_quantity": 0}])
        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(original, [{"line_index": 1, "new_quantity": 5}])
        self.assertIn("meer dan het factuurbedrag", str(ctx.exception))

    def test_reject_credit_on_credit(self) -> None:
        """Credit note op creditfactuur -> error."""
        original = self._create_invoice()
        cn = create_credit_note(original, [{"line_index": 0, "new_quantity": 3}])

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(cn, [{"line_index": 0, "new_quantity": 0}])
        self.assertIn("creditfactuur", str(ctx.exception))

    def test_reject_quantity_increase(self) -> None:
        """new_quantity >= origineel -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(original, [{"line_index": 0, "new_quantity": 5}])
        self.assertIn("lager", str(ctx.exception))

    def test_reject_quantity_higher_than_original(self) -> None:
        """new_quantity > origineel -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError):
            create_credit_note(original, [{"line_index": 0, "new_quantity": 10}])

    def test_reject_negative_quantity(self) -> None:
        """new_quantity < 0 -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(original, [{"line_index": 0, "new_quantity": -1}])
        self.assertIn(">= 0", str(ctx.exception))

    def test_reject_invalid_line_index(self) -> None:
        """line_index buiten bereik -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(original, [{"line_index": 99, "new_quantity": 0}])
        self.assertIn("bestaat niet", str(ctx.exception))

    def test_reject_negative_line_index(self) -> None:
        """Negatieve line_index -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError):
            create_credit_note(original, [{"line_index": -1, "new_quantity": 0}])

    def test_reject_empty_corrections(self) -> None:
        """Lege correcties -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(original, [])
        self.assertIn("Geen correcties", str(ctx.exception))

    def test_reject_duplicate_line_index(self) -> None:
        """Dubbele line_index -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_credit_note(
                original,
                [
                    {"line_index": 0, "new_quantity": 3},
                    {"line_index": 0, "new_quantity": 2},
                ],
            )
        self.assertIn("Dubbele", str(ctx.exception))

    def test_reject_missing_keys_in_correction(self) -> None:
        """Correctie zonder line_index of new_quantity -> error."""
        original = self._create_invoice()

        with self.assertRaises(InvoiceValidationError):
            create_credit_note(original, [{"line_index": 0}])


class CreditNoteDefensiveParsingTest(CreditNoteServiceTestBase):
    """Tests for defensive parsing of line_items."""

    def test_missing_unit_price_fallback_zero(self) -> None:
        """Ontbrekende unit_price -> fallback naar 0."""
        original = self._create_invoice(
            line_items=[
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    # unit_price ontbreekt
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                }
            ],
        )

        cn = create_credit_note(original, [{"line_index": 0, "new_quantity": 3}])

        # De credit komt uit de snapshot-line_total (niet uit de stuksprijs),
        # dus een ontbrekende unit_price maakt niet uit: 25,00 * 2/5 = 10,00.
        self.assertEqual(cn.line_items[0]["line_total"], "-10.00")

    def test_missing_tax_rate_fallback_zero(self) -> None:
        """Ontbrekende tax_rate -> fallback naar 0."""
        original = self._create_invoice(
            line_items=[
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    # tax_rate ontbreekt
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                }
            ],
        )

        cn = create_credit_note(original, [{"line_index": 0, "new_quantity": 3}])

        # line_tax komt uit de snapshot (2,25 * 2/5 = 0,90), niet uit een
        # herberekening met tax_rate. Een ontbrekende tax_rate crasht niet.
        self.assertEqual(cn.line_items[0]["line_tax"], "-0.90")

    def test_missing_product_name_fallback(self) -> None:
        """Ontbrekende product_name -> 'Onbekend product'."""
        original = self._create_invoice(
            line_items=[
                {
                    # product_name ontbreekt
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                }
            ],
        )

        cn = create_credit_note(original, [{"line_index": 0, "new_quantity": 3}])

        self.assertEqual(cn.line_items[0]["product_name"], "Onbekend product")

    def test_invalid_decimal_value_fallback(self) -> None:
        """Ongeldige decimal waarde -> fallback naar 0."""
        original = self._create_invoice(
            line_items=[
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "niet-een-getal",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                }
            ],
        )

        cn = create_credit_note(original, [{"line_index": 0, "new_quantity": 3}])

        self.assertEqual(cn.line_items[0]["unit_price"], "0.00")


class CreditNoteMultiVatTest(CreditNoteServiceTestBase):
    """Tests for credit notes with multiple VAT rates."""

    def test_multiple_vat_rates(self) -> None:
        """Credit note met 9% en 21% BTW-tarieven."""
        original = self._create_invoice(
            line_items=[
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                },
                {
                    "product_name": "Verzendkosten",
                    "quantity": 1,
                    "unit_price": "5.95",
                    "tax_rate": "0.2100",
                    "line_total": "5.95",
                    "line_tax": "1.25",
                    "is_shipping": True,
                },
            ],
        )

        cn = create_credit_note(
            original,
            [
                {"line_index": 0, "new_quantity": 3},
                {"line_index": 1, "new_quantity": 0},
            ],
        )

        self.assertEqual(len(cn.line_items), 2)
        # Shipping telt mee in de breakdown (consistent met de factuur, per tarief).
        self.assertEqual(len(cn.vat_breakdown), 2)
        rates = {b["rate"]: Decimal(b["amount"]) for b in cn.vat_breakdown}
        self.assertEqual(rates["0.0900"], Decimal("-0.90"))  # 25,00 * 2/5 = -10,00 -> -0,90
        self.assertEqual(rates["0.2100"], Decimal("-1.25"))  # 5,95 @ 21% -> -1,25


class CreditNoteExactnessTest(CreditNoteServiceTestBase):
    """Een volledige creditnota is exact de negatieve factuur."""

    def test_full_credit_equals_negative_invoice(self) -> None:
        """Alle regels volledig crediteren -> totalen exact negatief (excl-stand)."""
        original = self._create_invoice()  # 2x 25,00 @ 9%, totalen 50,00 / 4,50 / 54,50

        cn = create_credit_note(
            original,
            [{"line_index": 0, "new_quantity": 0}, {"line_index": 1, "new_quantity": 0}],
        )

        self.assertEqual(cn.total_excl_vat, -original.total_excl_vat)
        self.assertEqual(cn.total_vat, -original.total_vat)
        self.assertEqual(cn.total_incl_vat, -original.total_incl_vat)
        self.assertEqual(Decimal(cn.vat_breakdown[0]["amount"]), -Decimal("4.50"))

    def test_full_credit_b2c_uses_incl_stand(self) -> None:
        """B2C-factuur (incl): volledige credit van 1x EUR 2,00 geeft btw -0,17.

        De stand komt van de gekoppelde order (unit_price_incl gezet = B2C).
        In de excl-stand zou de btw -0,16 zijn; de incl-stand geeft -0,17,
        gelijk aan wat de klant betaalde.
        """
        from customers.models import Customer
        from orders.models import Order, OrderLine
        from products.models import PriceCategory, Product

        retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail", "display_incl_vat": True}
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Klant", email="k@example.com", price_category=retail
        )
        product = Product.objects.create(tenant=self.tenant, name="Brood 2 euro")
        invoice = self._create_invoice(
            invoice_number="MF-2026-0002",
            total_excl_vat=Decimal("1.83"),
            total_vat=Decimal("0.17"),
            total_incl_vat=Decimal("2.00"),
            line_items=[
                {
                    "product_name": "Brood 2 euro",
                    "quantity": 1,
                    "unit_price": "1.83",
                    "tax_rate": "0.0900",
                    "line_total": "1.83",
                    "line_tax": "0.17",
                    "is_shipping": False,
                }
            ],
            vat_breakdown=[
                {"rate": "0.0900", "rate_display": "9%", "base": "1.83", "amount": "0.17"}
            ],
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("2.00"),
            invoice=invoice,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            unit_price_incl=Decimal("2.00"),  # markeert B2C
            total_price=Decimal("1.83"),
            total_tax=Decimal("0.17"),
            tax_rate=Decimal("0.09"),
        )

        cn = create_credit_note(invoice, [{"line_index": 0, "new_quantity": 0}])

        self.assertEqual(cn.total_vat, Decimal("-0.17"))  # niet -0.16 (excl-stand)
        self.assertEqual(cn.total_incl_vat, Decimal("-2.00"))


class OudeCreditregelToerekeningTest(CreditNoteServiceTestBase):
    """Een oude creditregel zonder ``credit_line_index`` telt bij één regel, niet bij elke
    regel met dezelfde naam (prod: CN-2026-0002 blokkeerde de tweede Boterkoek-regel)."""

    def setUp(self) -> None:
        super().setUp()
        regel = {"product_name": "Boterkoek", "unit_price": "2.52", "tax_rate": "0.0900"}
        self.factuur = self._create_invoice(
            total_excl_vat=Decimal("35.32"),
            total_vat=Decimal("3.18"),
            total_incl_vat=Decimal("38.50"),
            line_items=[
                {**regel, "quantity": 8, "line_total": "20.18", "line_tax": "1.82"},
                {**regel, "quantity": 6, "line_total": "15.14", "line_tax": "1.36"},
            ],
        )
        oud = {**regel, "quantity": -8, "line_total": "-20.18", "line_tax": "-1.82"}
        Invoice.objects.create(
            invoice_number="CN-2026-0002",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today(),
            is_credit_note=True,
            credit_for=self.factuur,
            correction_reason="Boterkoek gecrediteerd",
            total_excl_vat=Decimal("-20.18"),
            total_vat=Decimal("-1.82"),
            total_incl_vat=Decimal("-22.00"),
            line_items=[oud],  # oud formaat: geen credit_line_index
            vat_breakdown=[],
            recipient_snapshot=self.factuur.recipient_snapshot,
        )

    def test_tweede_regel_met_dezelfde_naam_is_te_crediteren(self) -> None:
        cn = create_credit_note(self.factuur, [{"line_index": 1, "new_quantity": 0}])
        self.assertEqual(cn.total_incl_vat, Decimal("-16.50"))

    def test_de_regel_van_de_oude_credit_blijft_vol(self) -> None:
        with self.assertRaises(InvoiceValidationError):
            create_credit_note(self.factuur, [{"line_index": 0, "new_quantity": 7}])

    def test_toerekening_op_bedrag_dan_aantal(self) -> None:
        from orders.services.credit_note_service import credited_quantity

        self.assertEqual(credited_quantity(self.factuur, 0), 8)
        self.assertEqual(credited_quantity(self.factuur, 1), 0)


class TweeOudeCreditsOpGelijkeRegelsTest(CreditNoteServiceTestBase):
    """Twee oude credits op twee gelijke regels landen elk op een eigen regel."""

    def test_tweede_oude_credit_landt_op_de_tweede_regel(self) -> None:
        from orders.services.credit_note_service import credited_quantity

        regel = {
            "product_name": "Boterkoek",
            "quantity": 6,
            "unit_price": "2.52",
            "tax_rate": "0.0900",
            "line_total": "15.14",
            "line_tax": "1.36",
        }
        factuur = self._create_invoice(line_items=[dict(regel), dict(regel)])
        oud = {**regel, "quantity": -6, "line_total": "-15.14", "line_tax": "-1.36"}
        for nummer in ("CN-OUD-1", "CN-OUD-2"):
            Invoice.objects.create(
                invoice_number=nummer,
                tenant=self.tenant,
                invoice_date=date.today(),
                due_date=date.today(),
                is_credit_note=True,
                credit_for=factuur,
                total_excl_vat=Decimal("-15.14"),
                total_vat=Decimal("-1.36"),
                total_incl_vat=Decimal("-16.50"),
                line_items=[oud],
                vat_breakdown=[],
                recipient_snapshot=factuur.recipient_snapshot,
            )
        self.assertEqual(credited_quantity(factuur, 0), 6)
        self.assertEqual(credited_quantity(factuur, 1), 6)
