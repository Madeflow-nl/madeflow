"""Retour terugbetalen via factuur plus creditfactuur (COMMIT_28, besluit 1a)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import TwoTenantTestCase
from orders.models import DailyRevenue, Invoice, Order, OrderLine, Retour, RetourRegel, RetourStatus
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.retour_aanmelden import RetourGeweigerd
from orders.services.retour_terugbetalen import betaal_retour_terug, factuur_voor_retour
from orders.tests_services_credit_refund import _mollie_client
from payments.models import Payment
from products.models import Product

MOLLIE = "payments.refund_service.MollieClient"
DAG = date(2026, 3, 15)


class RetourTerugbetalenBasis(TwoTenantTestCase):
    """Order met 2 koffie en 2 thee, betaald via Mollie; retour van 1 koffie is binnen."""

    def setUp(self) -> None:
        super().setUp()
        Tenant.objects.filter(pk=self.tenant.pk).update(
            is_demo=False,
            mollie_api_key="test_retour_key",
            kvk_number="12345678",
            btw_number="NL001234567B01",
            iban="NL91ABNA0417164300",
        )
        self.tenant.refresh_from_db()
        koffie = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        thee = Product.objects.create(tenant=self.tenant, name="Thee", vat_category=self.vat_laag)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            created_via="webshop",
            order_date=timezone.make_aware(datetime(2026, 3, 15, 9, 0)),
            pickup_date=DAG,
            fulfilment_type="delivery",
            shipping_method="pakket",
            total=Decimal("21.80"),
            total_tax=Decimal("1.80"),
        )
        self.koffie = OrderLine.objects.create(
            order=self.order,
            product=koffie,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=thee,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        Payment.objects.create(
            order=self.order,
            amount=Decimal("21.80"),
            status="paid",
            method="ideal",
            mollie_payment_id="tr_retour",
            paid_at=timezone.now(),
        )
        self.retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.ONTVANGEN
        )
        self.regel = RetourRegel.objects.create(
            retour=self.retour,
            orderregel=self.koffie,
            aantal=1,
            ontvangen_aantal=1,
            terug_in_verkoop=True,
        )

    def _betaal(self, **mollie: Any) -> Any:
        with patch(MOLLIE, return_value=_mollie_client(**mollie)):
            return betaal_retour_terug(self.retour, self.user)


class RetourTerugbetalenTests(RetourTerugbetalenBasis):
    def test_factuur_betaald_en_credit_via_mollie(self) -> None:
        uitkomst = self._betaal()
        assert uitkomst is not None
        self.order.refresh_from_db()
        factuur = self.order.invoice
        assert factuur is not None
        self.assertTrue(factuur.is_paid)
        self.assertTrue(uitkomst.route.is_mollie, uitkomst.route.reason)
        self.assertEqual(uitkomst.creditfactuur.total_incl_vat, Decimal("-5.45"))
        self.assertEqual(self.order.status, "completed")
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.creditfactuur, uitkomst.creditfactuur)
        self.assertTrue(ActivityLog.objects.filter(action="webshop_retour_terugbetaald").exists())

    def test_bestaande_factuur_geen_tweede(self) -> None:
        factuur = factuur_voor_retour(self.order, self.user)
        self._betaal()
        self.assertEqual(
            Invoice.objects.for_tenant(self.tenant).filter(is_credit_note=False).count(), 1
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.invoice, factuur)

    def test_dubbel_geen_tweede_creditfactuur(self) -> None:
        eerste = self._betaal()
        tweede = self._betaal()
        assert eerste is not None and tweede is not None
        self.assertFalse(tweede.nieuw)
        self.assertEqual(eerste.creditfactuur, tweede.creditfactuur)
        self.assertEqual(
            Invoice.objects.for_tenant(self.tenant).filter(is_credit_note=True).count(), 1
        )

    def test_mollie_fout_creditfactuur_staat(self) -> None:
        from mollie.api.error import Error as MollieError

        client = _mollie_client()
        client.payments.get.return_value.refunds.create.side_effect = MollieError(
            "Insufficient balance"
        )
        with patch(MOLLIE, return_value=client):
            uitkomst = betaal_retour_terug(self.retour, self.user)
        assert uitkomst is not None
        uitkomst.creditfactuur.refresh_from_db()
        self.assertEqual(uitkomst.creditfactuur.credit_refund_status, "refund_failed")
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.ONTVANGEN)

    def test_niets_binnen_geen_factuur(self) -> None:
        RetourRegel.objects.filter(pk=self.regel.pk).update(ontvangen_aantal=0)
        self.assertIsNone(self._betaal())
        self.order.refresh_from_db()
        self.assertIsNone(self.order.invoice)

    def test_nog_niet_ontvangen_geweigerd(self) -> None:
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.LABEL_VERSTUURD)
        with self.assertRaises(RetourGeweigerd):
            self._betaal()

    def test_omzet_netto_een_keer(self) -> None:
        generate_daily_revenue(self.tenant, DAG)
        DailyRevenue.objects.for_tenant(self.tenant).update(accounting_sync_status="synced")
        self.order.refresh_from_db()
        uitkomst = self._betaal()
        assert uitkomst is not None
        dagomzet = sum(
            (d.total_incl_vat for d in DailyRevenue.objects.for_tenant(self.tenant)), Decimal("0")
        )
        facturen = sum(
            (f.total_incl_vat for f in Invoice.objects.for_tenant(self.tenant)), Decimal("0")
        )
        self.assertEqual(dagomzet, Decimal("0.00"))  # dagomzet plus correctie
        self.assertEqual(facturen, Decimal("16.35"))  # 21,80 min 5,45 voor 1 koffie

    def test_andere_tenant(self) -> None:
        vreemd = Retour(pk=self.retour.pk, tenant=self.other_tenant, order=self.order)
        with self.assertRaises(Retour.DoesNotExist):
            betaal_retour_terug(vreemd, self.user)

    def test_view_ontvangen_en_terugbetalen_een_melding(self) -> None:
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.LABEL_VERSTUURD)
        RetourRegel.objects.filter(pk=self.regel.pk).update(
            ontvangen_aantal=None, terug_in_verkoop=False
        )
        url = f"/orders/{self.order.pk}/retour/{self.retour.pk}/ontvangen/"
        with patch(MOLLIE, return_value=_mollie_client()):
            response = self.client.post(
                url,
                {f"ontvangen_{self.regel.pk}": "1", f"terug_{self.regel.pk}": "on"},
                follow=True,
            )
        self.assertContains(response, "€ 5,45 wordt teruggestort via Mollie.")
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.ONTVANGEN)
        self.assertIsNotNone(self.retour.creditfactuur)

    def test_klant_ziet_terugbetaald_pas_als_het_geld_terug_is(self) -> None:
        from orders.services.retour_aanmelden import retour_stand

        self._betaal(refund_status="pending")
        stand = retour_stand(self.order)
        assert stand is not None
        self.assertEqual(stand["lopend"][0]["status_label"], "Terugbetaling loopt")
        self.retour.refresh_from_db()
        assert self.retour.creditfactuur is not None
        Invoice.objects.filter(pk=self.retour.creditfactuur.pk).update(refunded_at=timezone.now())
        stand = retour_stand(self.order)
        assert stand is not None
        self.assertEqual(stand["lopend"][0]["status_label"], "Terugbetaald")

    def test_tweede_retour_zelfde_regel_eigen_creditfactuur(self) -> None:
        # Twee retouren van elk 1 koffie, kort na elkaar: geen "dubbel ingediend".
        eerste = self._betaal()
        tweede_retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.ONTVANGEN
        )
        RetourRegel.objects.create(
            retour=tweede_retour,
            orderregel=self.koffie,
            aantal=1,
            ontvangen_aantal=1,
            terug_in_verkoop=True,
        )
        with patch(MOLLIE, return_value=_mollie_client(refund_id="re_tweede")):
            tweede = betaal_retour_terug(tweede_retour, self.user)
        assert eerste is not None and tweede is not None
        self.assertTrue(tweede.nieuw)
        self.assertNotEqual(eerste.creditfactuur, tweede.creditfactuur)
        self.assertEqual(
            Invoice.objects.for_tenant(self.tenant).filter(is_credit_note=True).count(), 2
        )


class RetourVerzendkostenTests(RetourTerugbetalenBasis):
    """Verzendkosten terug bij herroeping van de hele bestelling (art. 6:230r BW), niet bij een deel."""

    def setUp(self) -> None:
        super().setUp()
        verzend = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            vat_category=self.vat_laag,
            is_shipping_fee=True,
        )
        self.verzendregel = OrderLine.objects.create(
            order=self.order,
            product=verzend,
            quantity=1,
            unit_price=Decimal("6.38"),
            total_price=Decimal("6.38"),
            total_tax=Decimal("0.57"),
            tax_rate=Decimal("0.0900"),
        )
        Order.objects.filter(pk=self.order.pk).update(
            total=Decimal("28.75"), total_tax=Decimal("2.37")
        )
        Payment.objects.filter(order=self.order).update(amount=Decimal("28.75"))
        self.thee = self.order.lines.get(product__name="Thee")

    def _alles_terug(self, retour: Retour) -> None:
        self.regel.aantal = self.regel.ontvangen_aantal = 2
        self.regel.save(update_fields=["aantal", "ontvangen_aantal"])
        RetourRegel.objects.create(
            retour=retour, orderregel=self.thee, aantal=2, ontvangen_aantal=2
        )

    def _verzend_gecrediteerd(self, creditfactuur: Invoice) -> int:
        return sum(
            -int(item.get("quantity", 0))
            for item in creditfactuur.line_items
            if item.get("product_name") == "Verzendkosten"
        )

    def test_hele_bestelling_terug_crediteert_de_verzendkosten(self) -> None:
        self._alles_terug(self.retour)
        uitkomst = self._betaal()
        assert uitkomst is not None
        self.assertEqual(self._verzend_gecrediteerd(uitkomst.creditfactuur), 1)
        factuur = Invoice.objects.get(pk=uitkomst.creditfactuur.credit_for_id)
        self.assertEqual(uitkomst.creditfactuur.total_incl_vat, -factuur.total_incl_vat)

    def test_deel_terug_crediteert_geen_verzendkosten(self) -> None:
        uitkomst = self._betaal()
        assert uitkomst is not None
        self.assertEqual(self._verzend_gecrediteerd(uitkomst.creditfactuur), 0)
        self.assertEqual(uitkomst.creditfactuur.total_incl_vat, Decimal("-5.45"))

    def test_tweede_retour_die_de_bestelling_compleet_maakt_crediteert_ze(self) -> None:
        eerste = self._betaal()  # 1 koffie: nog niet compleet
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.TERUGBETAALD)
        tweede_retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.ONTVANGEN
        )
        RetourRegel.objects.create(
            retour=tweede_retour, orderregel=self.koffie, aantal=1, ontvangen_aantal=1
        )
        RetourRegel.objects.create(
            retour=tweede_retour, orderregel=self.thee, aantal=2, ontvangen_aantal=2
        )
        with patch(MOLLIE, return_value=_mollie_client(refund_id="re_tweede")):
            tweede = betaal_retour_terug(tweede_retour, self.user)
        assert eerste is not None and tweede is not None
        self.assertEqual(self._verzend_gecrediteerd(eerste.creditfactuur), 0)
        self.assertEqual(self._verzend_gecrediteerd(tweede.creditfactuur), 1)

    def test_product_dat_niet_terug_kan_houdt_de_verzendkosten(self) -> None:
        # Alleen koffie terug; thee (bv. brood) kan niet terug: bestelling niet compleet.
        self.regel.aantal = self.regel.ontvangen_aantal = 2
        self.regel.save(update_fields=["aantal", "ontvangen_aantal"])
        uitkomst = self._betaal()
        assert uitkomst is not None
        self.assertEqual(self._verzend_gecrediteerd(uitkomst.creditfactuur), 0)

    def test_al_gecrediteerde_verzendkosten_niet_nog_eens(self) -> None:
        from orders.services.credit_note_service import create_credit_note

        factuur = factuur_voor_retour(self.order, self.user)
        idx = next(
            i
            for i, item in enumerate(factuur.line_items)
            if item.get("product_name") == "Verzendkosten"
        )
        create_credit_note(factuur, [{"line_index": idx, "new_quantity": 0}], reason="coulance")
        self._alles_terug(self.retour)
        uitkomst = self._betaal()
        assert uitkomst is not None
        self.assertEqual(self._verzend_gecrediteerd(uitkomst.creditfactuur), 0)

    def test_credited_quantity_telt_eerdere_creditfacturen(self) -> None:
        from orders.services.credit_note_service import create_credit_note, credited_quantity

        factuur = factuur_voor_retour(self.order, self.user)
        idx = next(
            i
            for i, item in enumerate(factuur.line_items)
            if item.get("product_name") == "Verzendkosten"
        )
        self.assertEqual(credited_quantity(factuur, idx), 0)
        create_credit_note(factuur, [{"line_index": idx, "new_quantity": 0}], reason="coulance")
        self.assertEqual(credited_quantity(factuur, idx), 1)

    def test_tweede_poging_neemt_de_eigen_creditfactuur_over(self) -> None:
        # Eerste poging maakte de creditfactuur, maar koppelde hem niet (timeout, dubbelklik).
        self._alles_terug(self.retour)
        eerste = self._betaal()
        assert eerste is not None
        Retour.objects.filter(pk=self.retour.pk).update(creditfactuur=None)
        tweede = self._betaal()
        assert tweede is not None
        self.assertFalse(tweede.nieuw)
        self.assertEqual(tweede.creditfactuur, eerste.creditfactuur)
        self.assertTrue(tweede.route.is_mollie, tweede.route.reason)
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.creditfactuur, eerste.creditfactuur)
        self.assertEqual(
            Invoice.objects.for_tenant(self.tenant).filter(is_credit_note=True).count(), 1
        )

    def test_nogmaals_na_volledige_terugbetaling_zegt_mollie(self) -> None:
        self._alles_terug(self.retour)
        self._betaal()
        nogmaals = self._betaal()
        assert nogmaals is not None
        self.assertTrue(nogmaals.route.is_mollie, nogmaals.route.reason)

    def test_regel_verdeeld_over_twee_retouren_komt_exact_uit(self) -> None:
        # 2 koffie a 4,585 excl.: twee keer afronden gaf 9,18 op een regel van 9,17.
        OrderLine.objects.filter(pk=self.koffie.pk).update(
            total_price=Decimal("9.17"), total_tax=Decimal("0.83"), unit_price=Decimal("4.585")
        )
        Order.objects.filter(pk=self.order.pk).update(total=Decimal("27.85"))
        Payment.objects.filter(order=self.order).update(amount=Decimal("27.85"))
        eerste = self._betaal()  # 1 koffie
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.TERUGBETAALD)
        tweede_retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.ONTVANGEN
        )
        RetourRegel.objects.create(
            retour=tweede_retour, orderregel=self.koffie, aantal=1, ontvangen_aantal=1
        )
        RetourRegel.objects.create(
            retour=tweede_retour, orderregel=self.thee, aantal=2, ontvangen_aantal=2
        )
        with patch(MOLLIE, return_value=_mollie_client(refund_id="re_tweede")):
            tweede = betaal_retour_terug(tweede_retour, self.user)
        assert eerste is not None and tweede is not None
        factuur = tweede.creditfactuur.credit_for
        assert factuur is not None
        samen = eerste.creditfactuur.total_incl_vat + tweede.creditfactuur.total_incl_vat
        self.assertEqual(samen, -factuur.total_incl_vat)
        self.assertTrue(tweede.route.is_mollie, tweede.route.reason)

    def test_identieke_tweede_indiening_van_een_halve_regel_is_dubbel(self) -> None:
        # Met het restbedrag kwam de tweede indiening een cent anders uit (5,00 vs 4,99)
        # en glipte hij langs de dubbel-check: twee creditfacturen, brood dubbel terug.
        from orders.services.credit_refund_service import create_credit_note_with_refund

        OrderLine.objects.filter(pk=self.koffie.pk).update(
            total_price=Decimal("9.17"), total_tax=Decimal("0.83"), unit_price=Decimal("4.585")
        )
        factuur = factuur_voor_retour(self.order, self.user)
        idx = next(
            i for i, item in enumerate(factuur.line_items) if item.get("product_name") == "Koffie"
        )
        correctie = [{"line_index": idx, "new_quantity": 1}]
        with (
            patch(MOLLIE, return_value=_mollie_client()),
            patch("orders.services.accounting_sync.sync_or_queue_invoice") as boekhouding,
        ):
            eerste = create_credit_note_with_refund(factuur, correctie, reason="x", actor=None)
            tweede = create_credit_note_with_refund(factuur, correctie, reason="x", actor=None)
        # Ook de dubbele gaat (idempotent) door. De factuur zelf gaat elke keer mee zolang
        # hij nog nooit geboekt is (hier vangt de mock het boeken af).
        credits = [c.args[0] for c in boekhouding.call_args_list if c.args[0].is_credit_note]
        self.assertEqual(len(credits), 2)
        self.assertTrue(eerste.is_new)
        self.assertFalse(tweede.is_new)
        self.assertEqual(tweede.credit_note, eerste.credit_note)
        self.assertEqual(
            Invoice.objects.for_tenant(self.tenant).filter(is_credit_note=True).count(), 1
        )

    def test_overname_start_een_nog_niet_gestarte_terugstorting(self) -> None:
        # Eerste poging legde de creditfactuur vast en viel weg vóór de Mollie-refund.
        from orders.services.credit_note_service import create_credit_note
        from orders.services.retour_terugbetalen import _correcties

        self._alles_terug(self.retour)
        factuur = factuur_voor_retour(self.order, self.user)
        reden = f"Retour {self.retour.pk} bij bestelling {self.order.order_number}"
        creditfactuur = create_credit_note(factuur, _correcties(factuur, self.retour), reason=reden)
        self.assertFalse(creditfactuur.credit_refunds.exists())
        with patch("orders.services.accounting_sync.sync_or_queue_invoice") as boekhouding:
            uitkomst = self._betaal()
        assert uitkomst is not None
        # Nooit buiten Moneybird: de creditfactuur, en vooraf de nog niet geboekte factuur.
        self.assertEqual([c.args[0] for c in boekhouding.call_args_list], [factuur, creditfactuur])
        self.assertTrue(ActivityLog.objects.filter(action="webshop_retour_terugbetaald").exists())
        self.assertEqual(uitkomst.creditfactuur, creditfactuur)
        self.assertTrue(uitkomst.route.is_mollie, uitkomst.route.reason)
        self.assertTrue(creditfactuur.credit_refunds.exists())
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.creditfactuur, creditfactuur)
