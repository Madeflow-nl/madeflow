"""Incasso op een bestelling van nul, ook bij bezorgen (koude blik 4, A).

Bij bezorgen geldt geen pad zonder incasso (besluit 1a). Maar kost de bezorging de
klant ook niets (100% korting en "korting ook over verzending"), dan kan incasso
evenmin: de eerste iDEAL-betaling van nul weigert ``mandate_confirm`` en de
machtiging vervalt stil. Dus weigeren met een reden, en de knop niet als werkende
keuze tonen.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from customers.models import Address
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services import ScheduleValidationError
from recurring_orders.services.mandate import request_mandate
from recurring_orders.services.self_start import (
    REASON_NUL_GEEN_INCASSO,
    afspraak_kost_niets,
    bestelling_kost_niets,
    evaluate_recurring_start,
)
from recurring_orders.tests_services_nulkorting import _NulklantBron


class BezorgingVanNulTests(_NulklantBron):
    def setUp(self) -> None:
        super().setUp()
        verzend = Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        ProductPrice.objects.create(
            product=verzend, category=self.price_category, price=Decimal("3.00")
        )
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Keukenstraat 4",
            postcode="1234 AB",
            city="Teststad",
        )
        self.account.discount_includes_shipping = True
        self.account.save(update_fields=["discount_includes_shipping"])
        self.template_order.fulfilment_type = "delivery"
        self.template_order.delivery_date = self.template_order.pickup_date
        self.template_order.save(update_fields=["fulfilment_type", "delivery_date"])
        self._incasso_open()

    def _vraag_machtiging(self) -> None:
        request_mandate(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 8),
            created_by_tenant=False,
        )

    def test_machtiging_op_een_bezorging_van_nul_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(ScheduleValidationError, REASON_NUL_GEEN_INCASSO):
            self._vraag_machtiging()
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())

    def test_poort_toont_geen_werkende_incassoknop_bij_nul(self) -> None:
        poort = evaluate_recurring_start(
            self.tenant, self.customer, self.account, order=self.template_order
        )
        self.assertFalse(poort.allowed)
        self.assertEqual(poort.reason, REASON_NUL_GEEN_INCASSO)

    def test_poort_laat_een_bezorging_met_verzendkosten_gewoon_door(self) -> None:
        """Kost hij iets (verzendkosten zonder korting), dan is incasso de weg."""
        self.account.discount_includes_shipping = False
        self.account.save(update_fields=["discount_includes_shipping"])
        poort = evaluate_recurring_start(
            self.tenant, self.customer, self.account, order=self.template_order
        )
        self.assertTrue(poort.allowed)

    def test_api_weigert_incasso_op_een_bezorging_van_nul(self) -> None:
        response = self.client.post(
            "/api/order-schedules/",
            data=json.dumps(
                {
                    "customer": self.customer.id,
                    "template_order": self.template_order.id,
                    "frequency": "weekly",
                    "weekday_mask": [],
                    "interval_days": None,
                    "start_date": "2026-05-08",
                    "payment_method": "direct_debit",
                }
            ),
            content_type="application/json",
            HTTP_HOST=self.tenant.domain or "testserver",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(REASON_NUL_GEEN_INCASSO, response.content.decode())

    def test_bestelling_kost_niets_telt_verzendkosten_mee(self) -> None:
        self.assertTrue(bestelling_kost_niets(self.template_order))
        self.account.discount_includes_shipping = False
        self.account.save(update_fields=["discount_includes_shipping"])
        self.template_order.customer.refresh_from_db()
        self.assertFalse(bestelling_kost_niets(self.template_order))

    def test_afspraak_kost_niets_rekent_op_de_template(self) -> None:
        from recurring_orders.services import create_schedule

        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 8),
            created_by_tenant=True,
        )
        self.assertTrue(afspraak_kost_niets(schedule))

    def test_met_een_lopende_machtiging_mag_een_bezorging_van_nul_er_wel_bij(self) -> None:
        """Geen eerste betaling nodig: de geldige machtiging wordt hergebruikt."""
        from payments.models import DirectDebitMandate

        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
        )
        self._vraag_machtiging()
        self.assertTrue(OrderSchedule.objects.for_tenant(self.tenant).exists())

    def test_lege_bestelling_of_onbekende_prijs_is_geen_bewijs_van_nul(self) -> None:
        """Dan beslist mandate_confirm zelf; de nul-toets weigert alleen aantoonbaar nul."""
        self.template_order.lines.all().delete()
        self.assertFalse(bestelling_kost_niets(self.template_order))
