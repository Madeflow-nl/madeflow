"""Datamigratie 0021: het kenmerk op bestaande vaste bestellingen die al zonder betaalweg liepen.

Op rekening, klant met 100% korting en zonder rekening-vinkje: die afspraak bestond
alleen omdat hij niets kostte. In productie raakt dat alleen schedule 19.
"""

from __future__ import annotations

from decimal import Decimal

from django.apps import apps as live_apps

from accounts.models import CustomerAccount
from recurring_orders._backfill_zonder_betaalweg import run
from recurring_orders.models import OrderSchedule
from recurring_orders.tests_services_nulkorting import _NulklantBron


class BackfillZonderBetaalwegTests(_NulklantBron):
    def _zonder_kenmerk(self) -> OrderSchedule:
        schedule = self._maak()
        OrderSchedule.objects.filter(pk=schedule.pk).update(zonder_betaalweg_bedoeld=False)
        schedule.refresh_from_db()
        return schedule

    def test_nulklant_op_rekening_zonder_vinkje_krijgt_het_kenmerk(self) -> None:
        schedule = self._zonder_kenmerk()

        self.assertEqual(run(live_apps), 1)

        schedule.refresh_from_db()
        self.assertTrue(schedule.zonder_betaalweg_bedoeld)

    def test_klant_met_vinkje_blijft_zonder_kenmerk(self) -> None:
        schedule = self._zonder_kenmerk()
        CustomerAccount.objects.filter(pk=self.account.pk).update(allows_on_account=True)

        self.assertEqual(run(live_apps), 0)
        schedule.refresh_from_db()
        self.assertFalse(schedule.zonder_betaalweg_bedoeld)

    def test_minder_dan_volle_korting_blijft_zonder_kenmerk(self) -> None:
        self._zonder_kenmerk()
        CustomerAccount.objects.filter(pk=self.account.pk).update(
            discount_percentage=Decimal("99.00")
        )
        self.assertEqual(run(live_apps), 0)

    def test_andere_betaalwijze_blijft_zonder_kenmerk(self) -> None:
        schedule = self._zonder_kenmerk()
        assert schedule.template is not None
        schedule.template.payment_method = "mollie"
        schedule.template.save(update_fields=["payment_method"])
        self.assertEqual(run(live_apps), 0)

    def test_schedule_19_bronbestelling_met_bedrag_maar_regels_zonder_toeslag(self) -> None:
        """Zoals Wilma: betaalde bron van 13,25 (mollie), template op rekening, regels kaal."""
        from orders.models import Order

        schedule = self._zonder_kenmerk()
        Order.objects.filter(pk=self.template_order.pk).update(
            total=Decimal("13.25"), payment_method="mollie"
        )

        self.assertEqual(run(live_apps), 1)
        schedule.refresh_from_db()
        self.assertTrue(schedule.zonder_betaalweg_bedoeld)

    def test_template_regel_met_tekst_krijgt_het_kenmerk(self) -> None:
        """Gratis is gratis: bij 100% korting is ook de tekst-toeslag nul."""
        schedule = self._zonder_kenmerk()
        assert schedule.template is not None
        schedule.template.lines.update(custom_text="Voor Els")
        self.assertEqual(run(live_apps), 1)

    def test_template_regel_met_optie_krijgt_het_kenmerk_ook_zonder_optievinkje(self) -> None:
        schedule = self._zonder_kenmerk()
        assert schedule.template is not None
        schedule.template.lines.update(
            selected_options=[{"id": "1", "name": "Gesneden", "price": "0.50"}]
        )
        self.assertEqual(run(live_apps), 1)

    def test_template_zonder_regels_blijft_zonder_kenmerk(self) -> None:
        schedule = self._zonder_kenmerk()
        assert schedule.template is not None
        schedule.template.lines.all().delete()
        self.assertEqual(run(live_apps), 0)

    def test_bezorg_template_blijft_zonder_kenmerk(self) -> None:
        schedule = self._zonder_kenmerk()
        assert schedule.template is not None
        type(schedule.template).objects.filter(pk=schedule.template.pk).update(
            fulfilment_type="delivery", pickup_location=None
        )
        self.assertEqual(run(live_apps), 0)
