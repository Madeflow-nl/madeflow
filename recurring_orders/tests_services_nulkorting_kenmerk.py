"""Het vaste kenmerk "zonder betaalweg bedoeld" op een vaste bestelling (koude blik 3, keuze 1a).

De generator leest niet meer de huidige accountstand om te raden waar een afspraak
vandaan komt, maar een kenmerk dat gezet wordt op het moment dat de afspraak bewust
zonder betaalweg op rekening gaat (een bestelling die de klant niets kost). Valt een
order van zo'n afspraak later niet op nul uit, dan geen order op rekening maar een
melding aan de bakker, wie de afspraak ook maakte.

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from alerts.models import Alert
from orders.models import Order
from recurring_orders.models import OrderSchedule
from recurring_orders.services import generate_due_order
from recurring_orders.services.mandate_switch import set_schedule_payment_method
from recurring_orders.tests_services_nulkorting import _betaalwijze, _NulklantBron


def _kenmerk(schedule: OrderSchedule) -> bool:
    schedule.refresh_from_db()
    return bool(schedule.zonder_betaalweg_bedoeld)


class KenmerkZettenTests(_NulklantBron):
    """Wanneer het kenmerk aan gaat."""

    def test_klant_die_niets_betaalt_krijgt_het_kenmerk(self) -> None:
        self.assertTrue(_kenmerk(self._maak()))

    def test_bakker_die_een_nul_afspraak_maakt_zet_het_kenmerk_ook(self) -> None:
        self.assertTrue(_kenmerk(self._maak(created_by_tenant=True)))

    def test_afspraak_met_een_bedrag_krijgt_het_kenmerk_niet(self) -> None:
        self._kost_iets()
        self.assertFalse(_kenmerk(self._maak(created_by_tenant=True)))

    def test_klant_op_rekening_krijgt_het_kenmerk_niet(self) -> None:
        self.account.discount_percentage = None
        self.account.allows_on_account = True
        self.account.save(update_fields=["discount_percentage", "allows_on_account"])
        self.assertFalse(_kenmerk(self._maak()))

    def test_bakker_zet_op_rekening_voor_volle_korting_zonder_vinkje(self) -> None:
        """Afspraak van echt nul (afhalen, 100% korting) die op mollie stond: kenmerk aan."""
        schedule = self._maak(created_by_tenant=True)
        assert schedule.template is not None
        schedule.template.payment_method = "mollie"
        schedule.template.save(update_fields=["payment_method"])
        OrderSchedule.objects.filter(pk=schedule.pk).update(zonder_betaalweg_bedoeld=False)
        schedule.refresh_from_db()

        set_schedule_payment_method(schedule, "on_account", actor=self.user)

        self.assertTrue(_kenmerk(schedule))

    def test_bakker_zet_een_afspraak_met_bedrag_op_rekening_zonder_kenmerk(self) -> None:
        """Koude blik 4, C: er valt iets te betalen, dus geen kenmerk en een gewone order."""
        self._kost_iets(Decimal("1.01"))
        schedule = self._maak(created_by_tenant=True)

        set_schedule_payment_method(schedule, "on_account", actor=self.user)

        self.assertFalse(_kenmerk(schedule))
        with patch("recurring_orders.services.generate.enqueue"):
            order = generate_due_order(schedule)
        assert order is not None
        self.assertEqual(order.payment_method, "on_account")
        self.assertGreater(order.total, Decimal("0.00"))
        self.assertFalse(Alert.objects.for_tenant(self.tenant).exists())

    def test_bakker_zet_op_rekening_voor_gewone_klant_zonder_kenmerk(self) -> None:
        self.account.discount_percentage = Decimal("10.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule = self._maak(created_by_tenant=True)

        set_schedule_payment_method(schedule, "on_account", actor=self.user)

        self.assertFalse(_kenmerk(schedule))


class KenmerkWissenTests(_NulklantBron):
    """Wanneer het kenmerk weer uit gaat."""

    def test_naar_incasso_wist_het_kenmerk(self) -> None:
        self._incasso_open()
        schedule = self._maak()
        self.assertTrue(_kenmerk(schedule))
        # De afspraak kost nu iets, dus incasso mag.
        self._kost_iets()
        assert schedule.template is not None
        regel = schedule.template.lines.get()
        regel.selected_options = self.regel.selected_options
        regel.save(update_fields=["selected_options"])

        set_schedule_payment_method(schedule, "direct_debit", actor=self.user)

        self.assertEqual(_betaalwijze(schedule), "direct_debit")
        self.assertFalse(_kenmerk(schedule))

    def test_bakker_zet_het_rekening_vinkje_aan_en_wist_het_kenmerk(self) -> None:
        from accounts.services.account_settings import save_account_setting

        schedule = self._maak()
        self.assertTrue(_kenmerk(schedule))

        save_account_setting(self.account, "allows_on_account", True)

        self.assertFalse(_kenmerk(schedule))


@patch("recurring_orders.services.generate.enqueue")
class GeneratorLeestHetKenmerkTests(_NulklantBron):
    """De generator volgt het kenmerk, niet wie de afspraak maakte of hoe het account nu staat."""

    def test_bakker_afspraak_met_kenmerk_korting_naar_tien_procent_wordt_overgeslagen(
        self, _mock_enqueue: MagicMock
    ) -> None:
        schedule = self._maak(created_by_tenant=True)
        self.assertTrue(_kenmerk(schedule))
        self.account.discount_percentage = Decimal("10.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()
        run_date = schedule.next_run_date

        order = generate_due_order(schedule)

        self.assertIsNone(order)
        self.assertFalse(
            Order.objects.for_tenant(self.tenant).filter(pk__gt=self.template_order.pk).exists()
        )
        schedule.refresh_from_db()
        self.assertGreater(schedule.next_run_date, run_date)
        self.assertEqual(
            Alert.objects.for_tenant(self.tenant)
            .filter(
                alert_type="recurring_kost_iets_zonder_betaalweg", related_object_id=schedule.pk
            )
            .count(),
            1,
        )

    def test_klant_afspraak_zonder_kenmerk_waar_het_vinkje_uitgaat_loopt_gewoon(
        self, _mock_enqueue: MagicMock
    ) -> None:
        """Vondst 2: zonder kenmerk geen stille overslag; het gedrag van voor deze branch."""
        self.account.discount_percentage = None
        self.account.allows_on_account = True
        self.account.save(update_fields=["discount_percentage", "allows_on_account"])
        schedule = self._maak()
        assert schedule.template is not None
        schedule.template.payment_method = "on_account"
        schedule.template.save(update_fields=["payment_method"])
        self.assertFalse(_kenmerk(schedule))
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        schedule.refresh_from_db()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.payment_method, "on_account")
        self.assertGreater(order.total, Decimal("0.00"))
        self.assertFalse(Alert.objects.for_tenant(self.tenant).exists())

    def test_melding_noemt_de_bedoeling_en_niet_wie_hem_startte(
        self, _mock_enqueue: MagicMock
    ) -> None:
        schedule = self._maak(created_by_tenant=True)
        self.account.discount_percentage = Decimal("10.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()

        generate_due_order(schedule)

        melding = Alert.objects.for_tenant(self.tenant).get()
        self.assertIn("zonder betaalweg", melding.message)
        self.assertNotIn("startte deze vaste bestelling zelf", melding.message)


class KenmerkHelpersTests(_NulklantBron):
    """De twee servicefuncties direct aangeroepen."""

    def test_kenmerk_na_betaalwijze_laat_mollie_ongemoeid(self) -> None:
        from recurring_orders.services.create import kenmerk_na_betaalwijze

        schedule = self._maak()
        assert schedule.template is not None
        schedule.template.payment_method = "mollie"
        schedule.template.save(update_fields=["payment_method"])

        kenmerk_na_betaalwijze(schedule)

        self.assertTrue(_kenmerk(schedule))

    def test_wis_kenmerk_bij_rekening_raakt_alleen_deze_klant(self) -> None:
        from recurring_orders.services.create import wis_kenmerk_bij_rekening

        schedule = self._maak()

        self.assertEqual(wis_kenmerk_bij_rekening(self.customer), 1)
        self.assertFalse(_kenmerk(schedule))
        self.assertEqual(wis_kenmerk_bij_rekening(self.customer), 0)
