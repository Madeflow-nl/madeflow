"""Welke betaling hoort bij welke aanvulling in de boekhouding (koude blik 19 dec, MIDDEL 3).

KRS-2026-3007 had drie bijbetalingen; elke aanvulling moet zijn eigen betaling krijgen,
ook als ze vóór de volgende sync allemaal binnen zijn. Verzonnen gegevens.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from orders.models import Invoice
from orders.services.aanvullende_factuur import maak_aanvullende_factuur, registreer_linkbetaling
from orders.services.accounting_payment_sync import mollie_candidates
from orders.services.factuur_orders import toegerekende_betalingen
from orders.services.invoice_receipts import record_receipts
from orders.tests_services_aanvullende_factuur import AanvullendeFactuurBasis
from payments.models import Payment

LINK = "orders.services.invoice_email.create_invoice_payment_link"


@patch(LINK)
class ToerekeningTest(AanvullendeFactuurBasis):
    def setUp(self) -> None:
        super().setUp()
        self._betaal_order("10.90", "tr_order")
        self.begin = timezone.now()

    def _bij(self, bedrag: str, ref: str, minuten: int) -> Payment:
        return Payment.objects.create(
            order=self.order,
            amount=Decimal(bedrag),
            status="paid",
            method="ideal",
            purpose=Payment.PURPOSE_MODIFICATION,
            mollie_payment_id=ref,
            paid_at=self.begin + timedelta(minutes=minuten),
        )

    def _twee_aanvullingen(self) -> tuple[Invoice, Invoice]:
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        eerste = maak_aanvullende_factuur(self.order)
        self._zet_brood(3)
        tweede = maak_aanvullende_factuur(self.order)
        assert eerste is not None and tweede is not None
        return eerste, tweede

    def test_twee_bijbetalingen_voor_de_sync_elk_bij_hun_eigen_aanvulling(
        self, _link: MagicMock
    ) -> None:
        eerste, tweede = self._twee_aanvullingen()
        self._bij("11.00", "tr_stol", 1)
        self._bij("5.45", "tr_brood", 2)
        self.assertEqual([c.ref for c in mollie_candidates(eerste)], ["tr_stol"])
        self.assertEqual([c.ref for c in mollie_candidates(tweede)], ["tr_brood"])

    def test_eigen_linkbetaling_pakt_geen_bijbetaling_van_een_ander(self, _link: MagicMock) -> None:
        eerste, tweede = self._twee_aanvullingen()
        self._bij("11.00", "tr_stol", 1)
        Invoice.objects.filter(pk=tweede.pk).update(is_paid=True, paid_at=timezone.now())
        tweede.refresh_from_db()
        registreer_linkbetaling(tweede)
        self.assertEqual(toegerekende_betalingen(tweede), [])
        with patch("orders.services.accounting_payment_sync._link_candidates", return_value=[]):
            self.assertNotIn("tr_stol", [c.ref for c in mollie_candidates(tweede)])
        self.assertEqual(
            [p.mollie_payment_id for p in toegerekende_betalingen(eerste)], ["tr_stol"]
        )

    def test_aanvulling_met_drie_bijbetalingen_boekt_ze_alle_drie(self, _link: MagicMock) -> None:
        # Zoals KRS-2026-3007: 11,00 + 15,00 + 8,00 op één aanvulling van 34,00.
        self._regel(self.order, self.stol, 3, "31.19", "2.81")
        self._bij("11.00", "tr_a", 1)
        self._bij("15.00", "tr_b", 2)
        self._bij("8.00", "tr_c", 3)
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None and aanvulling.is_paid
        rijen = record_receipts(aanvulling, "exact")
        self.assertEqual(sorted(r.source_ref for r in rijen), ["tr_a", "tr_b", "tr_c"])
        self.assertEqual(sum(r.amount for r in rijen), Decimal("34.00"))
