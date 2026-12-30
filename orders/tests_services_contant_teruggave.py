"""Contant teruggeven op een niet-contante betaling: de boeking sluit in elk pakket."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from kassa.services.retour import process_retour
from orders.models import DailyRevenue, Order
from orders.models.accounting import DailyRevenueDocumentType
from orders.services.accounting_entries import _content_v1
from orders.services.accounting_sync import _nothing_to_book, daily_revenue_document_type
from orders.services.contant_teruggave import (
    boek_contante_teruggave,
    is_verschuiving,
    verschoven_bedrag,
)
from orders.services.daily_revenue import (
    boekgroep_van,
    payment_breakdown_rows,
    verdeling_gemengd,
)
from orders.services.providers.exact_daily_revenue import _credit, _debit
from orders.services.providers.moneybird_verschuiving import journal_entries, push_verschuiving
from payments.models import Payment


class ContanteTeruggaveTests(MadeFlowTestCase):
    def _order(self, *betalingen: tuple[str, str]) -> Order:
        order: Order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="counter",
            created_via="kassa",
            order_date=timezone.now(),
            payment_method=betalingen[-1][0],
            total=sum((Decimal(b) for _, b in betalingen), Decimal("0")),
        )
        for methode, bedrag in betalingen:
            Payment.objects.create(
                order=order, method=methode, amount=Decimal(bedrag), status="paid"
            )
        return order

    def _verdeling(self, rij: DailyRevenue) -> dict[str, Decimal]:
        return {p["method"]: Decimal(p["amount"]) for p in rij.payment_breakdown}

    def test_pin_en_bitcoin_schuiven_naar_de_kas_en_contant_blijft_buiten(self) -> None:
        rij = boek_contante_teruggave(
            self._order(("contant", "5.00"), ("ideal", "2.00"), ("bitcoin", "1.00"))
        )

        assert rij is not None
        self.assertEqual(
            self._verdeling(rij),
            {"mollie": Decimal("2.00"), "bitcoin": Decimal("1.00"), "contant": Decimal("-3.00")},
        )
        self.assertEqual(rij.total_incl_vat, 0)
        self.assertTrue(is_verschuiving(rij))
        self.assertEqual(verschoven_bedrag(rij), Decimal("3.00"))

    def test_een_deel_gaat_van_de_oudste_betaling_af(self) -> None:
        order = self._order(("ideal", "3.00"), ("bitcoin", "4.00"), ("contant", "1.00"))

        rij = boek_contante_teruggave(order, bedrag=Decimal("5.00"))

        assert rij is not None
        self.assertEqual(
            self._verdeling(rij),
            {"mollie": Decimal("3.00"), "bitcoin": Decimal("2.00"), "contant": Decimal("-5.00")},
        )
        self.assertIsNone(
            boek_contante_teruggave(
                self._order(("contant", "3.00"), ("ideal", "3.00")), bedrag=Decimal("2.00")
            )
        )

    def test_alles_contant_boekt_niets(self) -> None:
        self.assertIsNone(boek_contante_teruggave(self._order(("contant", "5.00"))))
        self.assertFalse(DailyRevenue.objects.exists())

    def test_de_rij_wordt_geboekt_en_sluit(self) -> None:
        rij = boek_contante_teruggave(self._order(("ideal", "2.00")))
        assert rij is not None

        self.assertFalse(_nothing_to_book(rij.to_export_dict()))
        inhoud = _content_v1(rij)
        setup: dict[str, Any] = {
            "payment_accounts": {
                "mollie": "1300",
                "online": "1300",
                "contant": "1000",
                "cash": "1000",
            }
        }
        self.assertEqual(sum(_debit(inhoud, setup).values()), Decimal("0"))
        self.assertEqual(dict(_credit(inhoud, setup)), {})

    def test_moneybird_boekt_een_memoriaal_en_geen_factuur(self) -> None:
        rij = boek_contante_teruggave(self._order(("ideal", "2.00")))
        assert rij is not None
        rij.date = rij.booking_date = date(2030, 1, 1)

        self.assertEqual(
            daily_revenue_document_type(rij, "moneybird"), DailyRevenueDocumentType.JOURNAL
        )
        rij.total_incl_vat = Decimal("1.00")
        self.assertEqual(
            daily_revenue_document_type(rij, "moneybird"),
            DailyRevenueDocumentType.EXTERNAL_INVOICE,
        )

    def test_contante_retour_op_pin_boekt_de_verschuiving(self) -> None:
        order = self._order(("pin", "4.00"))

        process_retour(tenant=self.tenant, order_id=order.pk, reden="x", refund_methode="contant")

        [rij] = DailyRevenue.objects.all()
        self.assertEqual(
            self._verdeling(rij), {"pin": Decimal("4.00"), "contant": Decimal("-4.00")}
        )

    def test_in_delen_betaald_kan_niet_via_mollie_terug(self) -> None:
        order = self._order(("contant", "5.00"), ("mollie", "2.00"))

        with self.assertRaisesMessage(ValueError, "in delen betaald"):
            process_retour(
                tenant=self.tenant, order_id=order.pk, reden="x", refund_methode="mollie"
            )

    def test_verdeling_noemt_alleen_gemengd_betaalde_verkopen(self) -> None:
        gemengd = self._order(("contant", "5.00"), ("pin", "2.50"))
        gewoon = self._order(("pin", "3.00"))

        self.assertEqual(
            verdeling_gemengd([gemengd, gewoon]),
            {gemengd.pk: {"pin": Decimal("2.50"), "contant": Decimal("5.00")}},
        )

    def test_boekgroep_en_regels_per_groep(self) -> None:
        order = self._order(("contant", "1.00"), ("ideal", "1.00"), ("bitcoin", "1.00"))

        self.assertEqual(
            [boekgroep_van(p) for p in order.payments.order_by("pk")],
            ["contant", "mollie", "bitcoin"],
        )
        self.assertEqual(
            payment_breakdown_rows({"pin": Decimal("2.00"), "contant@7": Decimal("-2.00")}),
            [
                {"method": "pin", "amount": "2.00"},
                {"method": "contant", "amount": "-2.00", "kaslade": "7"},
            ],
        )

    def test_gewone_correctie_is_geen_verschuiving(self) -> None:
        rij: Any = SimpleNamespace(
            is_correction=True,
            total_incl_vat=Decimal("-5"),
            category_breakdown=[{}],
            payment_breakdown=[{}],
        )
        self.assertFalse(is_verschuiving(rij))

    def test_moneybird_boekt_op_de_rekeningen_van_de_betalingen(self) -> None:
        export = {
            "payment_breakdown": [
                {"method": "bitcoin", "amount": "2.00"},
                {"method": "contant", "amount": "-2.00", "kaslade": "7"},
            ]
        }
        with patch(
            "orders.services.daily_revenue_payment_sync.payment_target",
            side_effect=lambda _config, methode: ("", {"bitcoin": "B", "contant@7": "K7"}[methode]),
        ):
            regels = journal_entries(None, export)
            self.assertEqual(
                [(r["ledger_account_id"], r["debit"], r["credit"]) for r in regels],
                [("B", "2.00", "0"), ("K7", "0", "2.00")],
            )
            export["payment_breakdown"].pop()
            with self.assertRaises(AccountingSyncError):
                journal_entries(None, export)

    def test_moneybird_neemt_een_bestaand_document_over(self) -> None:
        mb = "orders.services.providers.moneybird."
        with (
            patch("orders.services.providers.moneybird_verschuiving.journal_entries") as regels,
            patch(mb + "_find_general_journal_document_by_reference", return_value="42"),
            patch(mb + "_request_with_retry") as post,
        ):
            self.assertEqual(push_verschuiving(None, {"date": "2026-12-03"}), "42")
        regels.assert_called_once()
        post.assert_not_called()
