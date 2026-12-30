"""Tekst-toeslag in de vaste bestelling (koude blik 3, vondst 3).

De template kopieerde de persoonlijke tekst van de bronbestelling niet mee. Daardoor
rekende de template (en dus de €0-toets op de afspraak, de bevestigpagina van de
machtiging en de generator) zonder tekst-toeslag, terwijl de bestelling die wel had:
`request_mandate` zag dan ten onrechte nul en weigerde.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from recurring_orders.services.mandate import request_mandate
from recurring_orders.services.self_start import nulpad_voor_afspraak, nulpad_voor_bestelling
from recurring_orders.tests_services_nulkorting import _betaalwijze, _NulklantBron


class TekstToeslagTests(_NulklantBron):
    def setUp(self) -> None:
        super().setUp()
        self.product.allows_custom_text = True
        self.product.custom_text_fee = Decimal("0.50")
        self.product.save(update_fields=["allows_custom_text", "custom_text_fee"])
        self.regel.custom_text = "Voor Els"
        self.regel.save(update_fields=["custom_text"])
        # Onder 100% korting kost de tekst iets (bij 100% is ook de tekst gratis).
        self.account.discount_percentage = Decimal("99.00")
        self.account.save(update_fields=["discount_percentage"])

    def test_template_neemt_de_tekst_over(self) -> None:
        schedule = self._maak(created_by_tenant=True)
        assert schedule.template is not None
        self.assertEqual(schedule.template.lines.get().custom_text, "Voor Els")

    def test_afspraak_en_bestelling_rekenen_hetzelfde(self) -> None:
        from recurring_orders.services.mandate_overview import (
            build_order_overview,
            build_schedule_overview,
        )

        schedule = self._maak(created_by_tenant=True)
        bestelling = build_order_overview(self.template_order, self.customer).total
        self.assertGreater(bestelling, Decimal("0.00"))
        self.assertEqual(build_schedule_overview(schedule, self.customer).total, bestelling)

    def test_bij_volle_korting_is_ook_de_tekst_gratis(self) -> None:
        self.account.discount_percentage = Decimal("100.00")
        self.account.save(update_fields=["discount_percentage"])
        self.assertTrue(nulpad_voor_bestelling(self.account, self.template_order))
        schedule = self._maak(created_by_tenant=True)
        self.assertTrue(nulpad_voor_afspraak(self.account, schedule))

    def test_machtiging_bij_een_tekst_toeslag_mag(self) -> None:
        self._incasso_open()
        schedule, mandate = request_mandate(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 6),
            created_by_tenant=False,
        )
        self.assertEqual(_betaalwijze(schedule), "direct_debit")
        self.assertEqual(mandate.status, "pending")
