"""Tests: de cadeaubon in de boeking (COMMIT_22).

Een verkochte bon is tegoed, geen omzet: een regel op 0% in de rubriek ``tegoedbon`` gaat
naar de rekening "Nog te leveren tegoedbonnen"; in Exact met btw-code 0 "geen btw". Betalen met een bon is de
betaalwijze "cadeaubon", die hetzelfde tegoed afboekt. Synthetische bedragen.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY, GIFT_VOUCHER_METHOD
from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services import accounting_entries as entries
from orders.services.accounting_setup_facts import SetupFacts, setup_facts
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.providers import exact_setup
from orders.services.providers import snelstart_daily_revenue as sdr
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.exact_daily_revenue import build_list_booking
from orders.tests_exact_fixtures import GL
from orders.tests_services_exact_list_booking import StekkerBase
from orders.tests_snelstart_list_booking import SnelStartListBase, _line
from payments.models import Payment
from products.models import Product, ProductCategory, VatCategory

D = Decimal
BON_EXACT = "22222222-aaaa-4bbb-8ccc-000000023140"
BON_SNELSTART = "23140000-aaaa-4bbb-8ccc-000000000000"
OMZET = [{"ledger_category": "8001", "rate": "0.0900", "base": "200.00", "amount": "18.00"}]
BON = {"ledger_category": GIFT_VOUCHER_LEDGER_CATEGORY, "rate": "0", "base": "50.00", "amount": "0"}


class ExactCadeaubonTests(StekkerBase):
    def _met_bonrekening(self) -> None:
        self._setup(
            payment_accounts={
                "contant": GL["1290"],
                "pin": GL["1296"],
                "mollie": GL["1295"],
                "cadeaubon": BON_EXACT,
            }
        )

    def test_dag_met_bonverkoop_sluit(self) -> None:
        """Omzet 218, bon verkocht voor 50, betaald 268: credit omzet en tegoed, debet betaling."""
        self._met_bonrekening()
        booking = build_list_booking(
            self.config,
            self._entry(
                lines=[*OMZET, BON],
                payments=[{"method": "pin", "amount": "268.00"}],
                total="268.00",
            ),
        )
        # Kasboek (PLAN_EXACT_KASBOEK): verkochte bon de kas in, pin de kas uit.
        self.assertEqual(booking.amounts[f"{BON_EXACT}|0"], D("50.00"))
        self.assertEqual(booking.amounts[f"{GL['1296']}|"], D("-268.00"))
        tegoed = [ln for ln in booking.payload["CashEntryLines"] if ln["GLAccount"] == BON_EXACT]
        self.assertEqual(len(tegoed), 1)
        # Meervoudige bon: code 0 "geen btw", niet een 0%-code (Remco, 7 dec 2026).
        self.assertEqual(tegoed[0]["VATCode"], "0")

    def test_bonverkoop_zonder_code_0_in_de_lijst_blijft_zonder_btw_code(self) -> None:
        self._met_bonrekening()
        creds = self.config.credentials
        creds[exact_setup.VAT_CODES_KEY] = [
            v for v in creds[exact_setup.VAT_CODES_KEY] if v["code"] != "0"
        ]
        self.config.save(update_fields=["credentials", "updated_at"])
        booking = build_list_booking(
            self.config,
            self._entry(
                lines=[*OMZET, BON],
                payments=[{"method": "pin", "amount": "268.00"}],
                total="268.00",
            ),
        )
        tegoed = [ln for ln in booking.payload["CashEntryLines"] if ln["GLAccount"] == BON_EXACT]
        self.assertNotIn("VATCode", tegoed[0])

    def test_inwisselen_boekt_het_tegoed_af(self) -> None:
        self._met_bonrekening()
        booking = build_list_booking(
            self.config,
            self._entry(
                lines=OMZET,
                payments=[
                    {"method": GIFT_VOUCHER_METHOD, "amount": "25.00"},
                    {"method": "pin", "amount": "193.00"},
                ],
                total="218.00",
            ),
        )
        self.assertEqual(booking.amounts[f"{BON_EXACT}|"], D("-25.00"))

    def test_zonder_bonrekening_wordt_niets_opgebouwd(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "cadeaubonnen"):
            build_list_booking(
                self.config,
                self._entry(
                    lines=[*OMZET, BON],
                    payments=[{"method": "pin", "amount": "268.00"}],
                    total="268.00",
                ),
            )

    def test_inwisselen_zonder_bonrekening_faalt(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "'cadeaubon'"):
            build_list_booking(
                self.config,
                self._entry(
                    lines=OMZET,
                    payments=[{"method": GIFT_VOUCHER_METHOD, "amount": "218.00"}],
                    total="218.00",
                ),
            )

    def test_inrichting_vraagt_de_bonrekening_alleen_bij_cadeaubonnen(self) -> None:
        zonder = exact_setup.validate_setup(
            self.config, exact_setup.current_setup(self.config), facts=SetupFacts()
        )
        met = exact_setup.validate_setup(
            self.config, exact_setup.current_setup(self.config), facts=SetupFacts(voucher=True)
        )
        self.assertFalse(any("cadeaubonnen" in e for e in zonder))
        self.assertIn("Kies een rekening voor cadeaubonnen (nog te leveren tegoed).", met)


class SnelStartCadeaubonTests(SnelStartListBase):
    def _met_bonrekening(self) -> None:
        setup = self.config.credentials[ss.SETUP_KEY]
        setup["payment_accounts"] = {**setup["payment_accounts"], "cadeaubon": BON_SNELSTART}
        self.config.save(update_fields=["credentials", "updated_at"])

    def test_bonverkoop_en_inwisselen_op_de_bonrekening(self) -> None:
        self._met_bonrekening()
        entry = self._entry(
            [
                _line("8000", "0.0900", "100.00", "9.00"),
                _line(GIFT_VOUCHER_LEDGER_CATEGORY, "0.0000", "50.00", "0.00"),
            ],
            {"pin": "149.00", "cadeaubon": "10.00"},
        )
        regels = sdr.build_list_booking(self.config, entry).payload["grootboekBoekingsRegels"]
        bon = [r for r in regels if r["grootboek"]["id"] == BON_SNELSTART]
        self.assertEqual(
            sorted((("credit" in r), r.get("credit", r.get("debet"))) for r in bon),
            [(False, 10.0), (True, 50.0)],
        )

    def test_zonder_bonrekening_geweigerd(self) -> None:
        entry = self._entry(
            [_line(GIFT_VOUCHER_LEDGER_CATEGORY, "0.0000", "50.00", "0.00")], {"pin": "50.00"}
        )
        with self.assertRaisesMessage(AccountingSyncError, "cadeaubonnen"):
            sdr.build_list_booking(self.config, entry)


class BoekingsregelCadeaubonTests(MadeFlowTestCase):
    def _row(self, lines: list[dict[str, str]], payments: list[dict[str, str]]) -> DailyRevenue:
        return DailyRevenue(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            ledger_vat_breakdown=lines,
            payment_breakdown=payments,
            total_incl_vat=sum((D(p["amount"]) for p in payments), D("0")),
        )

    def test_bonverkoop_met_btw_wordt_geweigerd(self) -> None:
        met_btw = {**BON, "rate": "0.0900", "amount": "4.50"}
        with self.assertRaisesMessage(entries.EntryContentError, "cadeaubon met btw"):
            entries._content_v1(self._row([met_btw], [{"method": "pin", "amount": "54.50"}]))

    def test_cadeaubon_is_een_boekgroep(self) -> None:
        content = entries._content_v1(
            self._row(OMZET, [{"method": GIFT_VOUCHER_METHOD, "amount": "218.00"}])
        )
        self.assertEqual(content["payments"], [{"group": "cadeaubon", "amount": "218.00"}])


class DagomzetCadeaubonTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="IJssalon", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Bolletje", is_active=True, vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)
        dag = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=dag,
            completed_at=dag,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=D("30.00"),
            total_tax=D("2.48"),
            payment_method="cod",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=D("27.52"),
            total_price=D("27.52"),
            total_tax=D("2.48"),
            tax_rate=D("0.0900"),
        )

    def test_deels_bon_deels_pin(self) -> None:
        """Bon van 25 op een rekening van 30, de rest gepind (split tender, 22a)."""
        Payment.objects.create(
            order=self.order, amount=D("25.00"), status="paid", method=GIFT_VOUCHER_METHOD
        )
        Payment.objects.create(order=self.order, amount=D("5.00"), status="paid", method="pin")

        (row,) = generate_daily_revenue(self.tenant, self.target_date)
        split = {b["method"]: D(b["amount"]) for b in row.payment_breakdown}
        self.assertEqual(split, {"cadeaubon": D("25.00"), "pin": D("5.00")})


class SetupFactsCadeaubonTests(MadeFlowTestCase):
    def test_rubriek_tegoedbon_maakt_de_bonrekening_nodig_maar_niet_de_nulrij(self) -> None:
        nul = VatCategory.objects.create(
            tenant=self.tenant, name="Nul", slug="nul", rate=D("0.0000")
        )
        self.assertFalse(setup_facts(self.tenant).voucher)
        categorie = ProductCategory.objects.create(
            tenant=self.tenant, name="Cadeaubonnen", ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY
        )
        bon = Product.objects.create(
            tenant=self.tenant, name="Cadeaubon", is_active=True, vat_category=nul
        )
        bon.categories.add(categorie)

        feiten = setup_facts(self.tenant)
        self.assertTrue(feiten.voucher)
        self.assertFalse(feiten.zero_rate)
