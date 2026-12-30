"""Vaste bestelling voor een klant met 100% korting (13 en 14 nov 2026).

Besluit van de productowner (14 nov, 1a): het pad zonder incasso geldt alleen als elke
bestelling echt nul kost: 100% korting, afhalen en geen regel met een bedrag
(een optie met meerprijs telt mee). Dan is incasso niet nodig en ook niet
mogelijk (Mollie weigert een eerste betaling van nul), en loopt de afspraak op
rekening. Kost hij wel iets, dan gaat incasso gewoon open.

Besluit 2a: valt een order van zo'n afspraak later toch niet op nul uit
(korting gedaald), dan geen order op rekening maar een melding aan de bakker,
en die run vervalt. Een afspraak op mollie, cod of incasso blijft zoals de
template zegt.

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone

from accounts.models import CustomerAccount
from alerts.models import Alert
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductOption, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services import ScheduleValidationError, create_schedule, generate_due_order
from recurring_orders.services.mandate import direct_debit_refusal_reason, request_mandate
from recurring_orders.services.self_start import (
    REASON_NIETS_TE_BETALEN,
    klant_betaalt_niets,
    nulpad_voor_afspraak,
    nulpad_voor_bestelling,
)

_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


def _betaalwijze(schedule: OrderSchedule) -> str:
    """De betaalwijze op de template van de afspraak."""
    schedule.refresh_from_db()
    assert schedule.template is not None
    return schedule.template.payment_method


class KlantBetaaltNietsTests(MadeFlowTestCase):
    """De voorwaarde op het account: 100% korting."""

    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            user=User.objects.create_user(username="nul", password="pw"),
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
        )

    def test_honderd_procent_korting_betaalt_niets(self) -> None:
        self.assertTrue(klant_betaalt_niets(self.account))

    def test_minder_dan_honderd_procent_betaalt_wel(self) -> None:
        self.account.discount_percentage = Decimal("99.99")
        self.assertFalse(klant_betaalt_niets(self.account))

    def test_zonder_korting_betaalt_wel(self) -> None:
        self.account.discount_percentage = None
        self.assertFalse(klant_betaalt_niets(self.account))

    def test_inactief_account_telt_niet(self) -> None:
        self.account.is_active = False
        self.assertFalse(klant_betaalt_niets(self.account))

    def test_zonder_account_betaalt_wel(self) -> None:
        self.assertFalse(klant_betaalt_niets(None))


class _NulklantBron(FrozenTimeMixin, MadeFlowTestCase):
    """Een nulklant zonder rekening met een betaalde (nul euro) afhaalbestelling."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.customer.email = "nul@example.com"
        self.customer.save(update_fields=["email"])
        self.account = CustomerAccount.objects.create(
            user=User.objects.create_user(username="nul", password="pw"),
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )
        # Zo komt hij uit de webshop: betaalwijze Mollie, bedrag nul.
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        self.regel = OrderLine.objects.create(
            order=self.template_order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("0.00"),
            total_price=Decimal("0.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0900"),
        )

    def _met_optie_met_meerprijs(self, meerprijs: Decimal = Decimal("0.50")) -> None:
        """Een optie met meerprijs die de korting niet raakt (`discount_includes_options` uit)."""
        optie = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=meerprijs
        )
        self.regel.selected_options = [
            {"id": str(optie.pk), "name": "Gesneden", "price": str(meerprijs)}
        ]
        self.regel.save(update_fields=["selected_options"])

    def _kost_iets(self, meerprijs: Decimal = Decimal("0.50")) -> None:
        """Een afspraak die iets kost: 99% korting plus een optie met meerprijs.

        Bij 100% korting kan afhalen niets meer kosten (gratis is gratis, ook opties en
        tekst); voor "er valt iets te betalen" is de korting daarom net geen 100%.
        """
        self._met_optie_met_meerprijs(meerprijs)
        self.account.discount_percentage = Decimal("99.00")
        self.account.save(update_fields=["discount_percentage"])

    def _incasso_open(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        patcher = patch(_CLIENT)
        mock_client = patcher.start()
        client = MagicMock()
        client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
        mock_client.return_value = client
        self.addCleanup(patcher.stop)

    def _maak(self, *, created_by_tenant: bool = False) -> OrderSchedule:
        return create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 6),
            created_by_tenant=created_by_tenant,
        )


class NulpadVoorBestellingTests(_NulklantBron):
    """Alleen een bestelling die echt niets kost opent het pad zonder incasso."""

    def test_afhalen_zonder_bedrag_is_het_nulpad(self) -> None:
        self.assertTrue(nulpad_voor_bestelling(self.account, self.template_order))

    def test_optie_met_meerprijs_is_bij_volle_korting_ook_gratis(self) -> None:
        """Gratis is gratis: bij 100% korting telt het optie-vinkje als aan."""
        self._met_optie_met_meerprijs()
        self.assertTrue(nulpad_voor_bestelling(self.account, self.template_order))

    def test_optie_met_meerprijs_die_de_korting_meekrijgt_is_wel_het_nulpad(self) -> None:
        self._met_optie_met_meerprijs()
        self.account.discount_includes_options = True
        self.assertTrue(nulpad_voor_bestelling(self.account, self.template_order))

    def test_bezorgen_is_geen_nulpad(self) -> None:
        """Bezorgen kost verzendkosten; dat toetsen we niet na, het is gewoon geen nulpad."""
        self.template_order.fulfilment_type = "delivery"
        self.assertFalse(nulpad_voor_bestelling(self.account, self.template_order))

    def test_zonder_volle_korting_is_geen_nulpad(self) -> None:
        self.account.discount_percentage = Decimal("50.00")
        self.assertFalse(nulpad_voor_bestelling(self.account, self.template_order))

    def test_incasso_blijft_open_bij_een_bedrag(self) -> None:
        """De klant-poort vraagt geen bedrag; incasso staat voor de nulklant gewoon open."""
        self._incasso_open()
        self.assertIsNone(direct_debit_refusal_reason(self.tenant, self.customer))

    def test_machtiging_op_een_bestelling_van_nul_wordt_geweigerd(self) -> None:
        """Service-vangnet: een machtiging die nooit bevestigd kan worden, maken we niet."""
        self._incasso_open()
        with self.assertRaisesMessage(ScheduleValidationError, REASON_NIETS_TE_BETALEN):
            request_mandate(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=date(2026, 5, 6),
                created_by_tenant=False,
            )
        self.assertFalse(OrderSchedule.objects.for_tenant(self.tenant).exists())

    def test_machtiging_bij_een_optie_met_meerprijs_mag_wel(self) -> None:
        self._incasso_open()
        self._kost_iets()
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


class AanmakenVoorNulklantTests(_NulklantBron):
    """Het service-vangnet: `create_schedule` laat hem door en zet hem op rekening."""

    @patch("recurring_orders.services.create.enqueue")
    def test_nulklant_zonder_rekening_krijgt_een_lopende_afspraak_op_rekening(
        self, mock_enqueue: MagicMock
    ) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            schedule = self._maak()

        schedule.refresh_from_db()
        self.assertTrue(schedule.is_active)
        self.assertFalse(schedule.awaiting_confirmation)
        self.assertEqual(_betaalwijze(schedule), "on_account")
        # De gewone bevestigingsmail, net als bij een klant op rekening.
        soorten = [c.kwargs["mail_type"] for c in mock_enqueue.call_args_list]
        self.assertEqual(soorten, ["recurring_schedule_created"])

    def test_ook_de_bakker_krijgt_voor_hem_een_afspraak_op_rekening(self) -> None:
        """Backoffice "Zoals deze bestelling": niet de Mollie van de bron."""
        schedule = self._maak(created_by_tenant=True)
        self.assertEqual(_betaalwijze(schedule), "on_account")

    def test_bestelling_met_een_bedrag_gaat_niet_zonder_incasso(self) -> None:
        """Een optie met meerprijs: geen nulpad, dus de klant zonder rekening wordt geweigerd."""
        self._kost_iets()
        with self.assertRaises(ScheduleValidationError):
            self._maak()

    def test_bakker_vanuit_ideal_krijgt_een_afspraak_op_rekening(self) -> None:
        """Besluit 19 nov 2026, 2a: ook de bakker krijgt geen afspraak die blijft hangen."""
        self._kost_iets()
        schedule = self._maak(created_by_tenant=True)
        self.assertEqual(_betaalwijze(schedule), "on_account")

    def test_bakker_houdt_een_betaalwijze_die_doorloopt(self) -> None:
        """``cod`` en ``not_paid`` brengt de generator direct naar processing."""
        self._kost_iets()
        for bron in ("cod", "not_paid"):
            with self.subTest(bron=bron):
                OrderSchedule.objects.filter(template_order=self.template_order).delete()
                self.template_order.payment_method = bron
                self.template_order.save(update_fields=["payment_method"])
                schedule = self._maak(created_by_tenant=True)
                self.assertEqual(_betaalwijze(schedule), bron)

    def test_bakker_niet_betaald_naar_rekening_als_betaling_vooraf_verplicht_is(self) -> None:
        """Met ``require_payment_before_processing`` blijft ``not_paid`` ook hangen."""
        self._kost_iets()
        self.tenant.require_payment_before_processing = True
        self.tenant.save(update_fields=["require_payment_before_processing"])
        self.template_order.payment_method = "not_paid"
        self.template_order.save(update_fields=["payment_method"])
        schedule = self._maak(created_by_tenant=True)
        self.assertEqual(_betaalwijze(schedule), "on_account")

    def test_gewone_klant_zonder_rekening_wordt_nog_steeds_geweigerd(self) -> None:
        """Regressie: zonder 100% korting blijft incasso de enige klant-weg."""
        self.account.discount_percentage = Decimal("10.00")
        self.account.save(update_fields=["discount_percentage"])
        with self.assertRaises(ScheduleValidationError):
            self._maak()

    def test_gewone_klant_op_rekening_krijgt_een_afspraak_op_rekening(self) -> None:
        """Een webshopbestelling met iDEAL wordt geen Mollie-afspraak (19 nov 2026).

        De generator maakt bij ``mollie`` een order zonder betaallink die nooit door
        ``pending`` komt; de klant koopt op rekening, dus daar hoort de afspraak.
        """
        self.account.discount_percentage = None
        self.account.allows_on_account = True
        self.account.save(update_fields=["discount_percentage", "allows_on_account"])
        schedule = self._maak()
        self.assertEqual(_betaalwijze(schedule), "on_account")
        self.assertFalse(schedule.zonder_betaalweg_bedoeld)

    @patch("recurring_orders.services.generate.enqueue")
    def test_eerste_order_van_een_klantstart_vanuit_ideal_gaat_in_productie(
        self, _mock_enqueue: MagicMock
    ) -> None:
        """Regressie 19 nov 2026: de cron-order staat niet op wacht-op-betaling."""
        self._kost_iets()
        self.account.allows_on_account = True
        self.account.save(update_fields=["allows_on_account"])
        schedule = self._maak()

        order = generate_due_order(schedule)

        assert order is not None
        order.refresh_from_db()
        self.assertEqual(order.payment_method, "on_account")
        self.assertEqual(order.status, "processing")

    def test_klant_komt_altijd_op_rekening_wat_de_bron_ook_was(self) -> None:
        """Besluit 19 nov 2026, 1a: ook ``bitcoin``, ``pin``, ``contant`` en ``cod``."""
        self.account.discount_percentage = None
        self.account.allows_on_account = True
        self.account.save(update_fields=["discount_percentage", "allows_on_account"])
        for bron in ("bitcoin", "pin", "contant", "cod", "not_paid"):
            with self.subTest(bron=bron):
                OrderSchedule.objects.filter(template_order=self.template_order).delete()
                self.template_order.payment_method = bron
                self.template_order.save(update_fields=["payment_method"])
                schedule = self._maak()
                self.assertEqual(_betaalwijze(schedule), "on_account")


@patch("recurring_orders.services.generate.enqueue")
class GeneratorVoorNulklantTests(_NulklantBron):
    """De wekelijkse bestelling: van nul op rekening, anders een melding."""

    def test_generator_maakt_een_op_rekening_order_van_nul_in_processing(
        self, _mock_enqueue: MagicMock
    ) -> None:
        schedule = self._maak()
        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        order.refresh_from_db()
        self.assertEqual(order.payment_method, "on_account")
        self.assertEqual(order.total, Decimal("0.00"))
        # Zelfde status als elke andere op-rekening-generatie: geen hangende pending.
        self.assertEqual(order.status, "processing")
        self.assertFalse(Alert.objects.for_tenant(self.tenant).exists())

    def test_korting_gedaald_geeft_geen_order_op_rekening_maar_een_melding(
        self, mock_enqueue: MagicMock
    ) -> None:
        schedule = self._maak()
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()
        run_date = schedule.next_run_date

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        self.assertIsNone(order)
        self.assertFalse(
            Order.objects.for_tenant(self.tenant).filter(pk__gt=self.template_order.pk).exists()
        )
        schedule.refresh_from_db()
        self.assertGreater(schedule.next_run_date, run_date)
        meldingen = Alert.objects.for_tenant(self.tenant).filter(
            alert_type="recurring_kost_iets_zonder_betaalweg",
            related_object_id=schedule.pk,
        )
        self.assertEqual(meldingen.count(), 1)
        # Geen klantmail over een bestelling die er niet is.
        self.assertFalse(
            any(
                c.kwargs.get("mail_type") == "auto_recurring_order_created"
                for c in mock_enqueue.call_args_list
            )
        )

    def test_tweede_overgeslagen_run_geeft_geen_tweede_open_melding(
        self, _mock_enqueue: MagicMock
    ) -> None:
        schedule = self._maak()
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()
        generate_due_order(schedule)
        schedule.refresh_from_db()
        generate_due_order(schedule)
        self.assertEqual(
            Alert.objects.for_tenant(self.tenant)
            .filter(alert_type="recurring_kost_iets_zonder_betaalweg")
            .count(),
            1,
        )

    def test_klant_op_rekening_krijgt_gewoon_zijn_order_met_bedrag(
        self, _mock_enqueue: MagicMock
    ) -> None:
        """Regressie: zet de bakker het rekening-vinkje aan, dan is er een betaalweg."""
        from accounts.services.account_settings import save_account_setting

        schedule = self._maak()
        self.account.discount_percentage = None
        self.account.save(update_fields=["discount_percentage"])
        save_account_setting(self.account, "allows_on_account", True)
        schedule.refresh_from_db()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.payment_method, "on_account")
        self.assertGreater(order.total, Decimal("0.00"))

    def test_bestaande_mollie_afspraak_blijft_mollie(self, _mock_enqueue: MagicMock) -> None:
        """Besluit 2a: alleen de template bepaalt; de generator forceert niets naar rekening."""
        schedule = self._maak()
        assert schedule.template is not None
        schedule.template.payment_method = "mollie"
        schedule.template.save(update_fields=["payment_method"])
        schedule.refresh_from_db()

        order = generate_due_order(schedule)

        assert order is not None
        order.refresh_from_db()
        self.assertEqual(order.payment_method, "mollie")

    def test_overgeslagen_run_markeert_de_uitzondering_van_die_dag(
        self, _mock_enqueue: MagicMock
    ) -> None:
        """Zelfde als de andere overslaan-paden: de uitzondering is daarna afgehandeld."""
        from core.models.audit_log import ActorType
        from recurring_orders.models import SOORT_AFWIJKEND, ScheduleRunException

        schedule = self._maak()
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()
        uitzondering = ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=schedule,
            run_date=schedule.next_run_date,
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.product.pk, "quantity": 3}],
            created_by_actor=ActorType.CUSTOMER,
        )

        self.assertIsNone(generate_due_order(schedule))

        uitzondering.refresh_from_db()
        self.assertIsNotNone(uitzondering.afgehandeld_op)
        self.assertIsNone(uitzondering.toegepast_op_order)

    def test_bakker_afspraak_op_rekening_zonder_vinkje_en_zonder_korting_krijgt_gewoon_een_order(
        self, _mock_enqueue: MagicMock
    ) -> None:
        """Regressie (review 2): zo'n afspraak werd altijd gefactureerd; die blijft lopen."""
        self.account.discount_percentage = None
        self.account.save(update_fields=["discount_percentage"])
        schedule = self._maak(created_by_tenant=True)
        assert schedule.template is not None
        schedule.template.payment_method = "on_account"
        schedule.template.save(update_fields=["payment_method"])
        schedule.refresh_from_db()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.payment_method, "on_account")
        self.assertGreater(order.total, Decimal("0.00"))
        self.assertFalse(Alert.objects.for_tenant(self.tenant).exists())


class NulpadVoorAfspraakTests(_NulklantBron):
    """Dezelfde toets als `nulpad_voor_bestelling`, op een bestaande afspraak."""

    def test_afspraak_van_nul_is_het_nulpad(self) -> None:
        self.assertTrue(nulpad_voor_afspraak(self.account, self._maak()))

    def test_afspraak_met_een_bedrag_is_geen_nulpad(self) -> None:
        self._kost_iets()
        self.assertFalse(nulpad_voor_afspraak(self.account, self._maak(created_by_tenant=True)))

    def test_zonder_volle_korting_is_geen_nulpad(self) -> None:
        schedule = self._maak()
        self.account.discount_percentage = Decimal("50.00")
        self.assertFalse(nulpad_voor_afspraak(self.account, schedule))


class IncassoOpEenNulAfspraakTests(_NulklantBron):
    """Review 2, bevinding 3: ook de bakker zet een nul-afspraak niet op incasso."""

    def test_bakker_kan_een_nul_afspraak_niet_op_incasso_zetten(self) -> None:
        from recurring_orders.services.mandate_switch import set_schedule_payment_method

        self._incasso_open()
        schedule = self._maak()
        with self.assertRaisesMessage(ScheduleValidationError, REASON_NIETS_TE_BETALEN):
            set_schedule_payment_method(schedule, "direct_debit", actor=self.user)
        self.assertEqual(_betaalwijze(schedule), "on_account")

    def test_api_geeft_400_met_de_reden(self) -> None:
        import json

        self._incasso_open()
        schedule = self._maak()
        response = self.client.post(
            f"/api/order-schedules/{schedule.pk}/template-payment-method/",
            data=json.dumps({"payment_method": "direct_debit"}),
            content_type="application/json",
            HTTP_HOST=self.tenant.domain or "testserver",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(REASON_NIETS_TE_BETALEN, response.content.decode())

    def test_afspraak_met_een_bedrag_mag_wel_op_incasso(self) -> None:
        from recurring_orders.services.mandate_switch import set_schedule_payment_method

        self._incasso_open()
        self._kost_iets()
        schedule = self._maak(created_by_tenant=True)
        set_schedule_payment_method(schedule, "direct_debit", actor=self.user)
        self.assertEqual(_betaalwijze(schedule), "direct_debit")


class AanmaakMailVoorNulAfspraakTests(_NulklantBron):
    """Review 2, bevinding 2: de aanmaakmail belooft de nulklant geen factuur."""

    def _html(self, schedule: OrderSchedule) -> str:
        from django.template.loader import render_to_string

        from notifications.context.recurring_orders import build_recurring_schedule_created_context

        context = build_recurring_schedule_created_context(schedule)
        return " ".join(render_to_string("emails/recurring_schedule_created.html", context).split())

    def test_nul_afspraak_zegt_niets_te_betalen_en_geen_factuur(self) -> None:
        html = self._html(self._maak())
        self.assertIn("Je hoeft niets te betalen.", html)
        self.assertNotIn("een factuur", html)

    def test_afspraak_met_een_bedrag_noemt_de_factuur_nog(self) -> None:
        """Regressie: klant op rekening met een bedrag leest zijn factuurritme."""
        self.account.discount_percentage = None
        self.account.allows_on_account = True
        self.account.save(update_fields=["discount_percentage", "allows_on_account"])
        html = self._html(self._maak())
        self.assertIn("een factuur", html)
        self.assertNotIn("Je hoeft niets te betalen.", html)
