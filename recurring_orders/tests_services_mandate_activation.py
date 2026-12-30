"""De betaalde eerste betaling maakt de machtiging (PLAN_HERHALING_INCASSO COMMIT_7).

Het mandaat-id komt uit het bij Mollie opgehaalde payment-object, nooit uit de
webhook-body. Zonder dat id is er wel geld maar geen machtiging, en dat moet de
bakker zien.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from alerts.models import Alert
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit import (
    ACTIVATE_ACTIVATED,
    ACTIVATE_ALREADY,
    ACTIVATE_NO_MANDATE_ID,
    activate_mandate,
    handle_first_payment_paid,
    is_mandate_first_order,
)
from products.models import Product, ProductPrice
from recurring_orders.models import ScheduleOrderLink
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate import (
    activate_schedule_after_mandate,
    ensure_customer_account_for_mandate,
)

RUN_DAY = date(2026, 5, 8)


def _mollie_payment(mandate_id: str | None = "mdt_abc") -> MagicMock:
    """Een opgehaald Mollie-payment-object met (of zonder) machtiging."""
    obj = MagicMock()
    obj.mandate_id = mandate_id
    return obj


class MandateActivationTests(FrozenTimeMixin, MadeFlowTestCase):
    """Van betaalde eerste bestelling naar een lopende vaste bestelling."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="De Lindehoeve",
            address="Lindeweg 3, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Lebrain",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        self.schedule.refresh_from_db()
        # Zoals request_mandate hem achterlaat: wachtend op de bevestiging.
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])

        self.eerste_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("8.72"),
            fulfilment_type="pickup",
            pickup_date=RUN_DAY,
            pickup_location=self.location,
        )
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self.eerste_order, run_date=RUN_DAY
        )
        self.payment = Payment.objects.create(
            order=self.eerste_order,
            amount=Decimal("8.72"),
            status="paid",
            mollie_payment_id="tr_first1",
        )
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            first_payment=self.payment,
            invite_sent_at=timezone.now(),
        )
        self.payment.refresh_from_db()

    def test_machtiging_wordt_geldig_met_het_id_van_mollie(self) -> None:
        resultaat = handle_first_payment_paid(self.payment, _mollie_payment("mdt_abc"))

        self.assertEqual(resultaat, ACTIVATE_ACTIVATED)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        self.assertEqual(self.mandate.mollie_mandate_id, "mdt_abc")
        self.assertIsNotNone(self.mandate.confirmed_at)

    def test_herhaling_gaat_aan_vanaf_de_afhaal_na_de_eerste(self) -> None:
        activate_schedule_after_mandate(self.mandate)

        self.schedule.refresh_from_db()
        self.assertTrue(self.schedule.is_active)
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 15))

    def test_bevestigen_haalt_de_herhaling_uit_de_wacht(self) -> None:
        activate_schedule_after_mandate(self.mandate)

        self.schedule.refresh_from_db()
        self.assertTrue(self.schedule.is_active)
        self.assertFalse(self.schedule.awaiting_confirmation)

    def test_meewachtende_herhaling_gaat_mee_aan(self) -> None:
        """Eén machtiging dekt alle vaste bestellingen van deze klant.

        Zette de klant er twee klaar voordat hij bevestigde, dan hangt het mandaat
        maar aan de eerste. Zonder deze stap blijft de tweede eeuwig stilstaan:
        geen mail meer, geen brood, en onzichtbaar voor de klant.
        """
        from recurring_orders.models import OrderSchedule
        from recurring_orders.models.template import ScheduleTemplate

        tweede_template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="direct_debit",
        )
        tweede = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template=tweede_template,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )

        activate_schedule_after_mandate(self.mandate)

        tweede.refresh_from_db()
        self.assertTrue(tweede.is_active)
        self.assertFalse(tweede.awaiting_confirmation)

    def test_gestopte_herhaling_komt_niet_vanzelf_terug(self) -> None:
        """De schade waar dit hele plan om begonnen is.

        Een herhaling die de klant bewust stopte staat op inactief met de
        betaalwijze incasso, precies zoals een wachtende aanvraag. Op de oude
        heuristiek ging hij mee aan bij de eerstvolgende bevestiging: brood
        bakken en geld afschrijven voor een bestelling die niemand meer wilde.
        """
        from recurring_orders.models import OrderSchedule
        from recurring_orders.models.template import ScheduleTemplate

        gestopt_template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="direct_debit",
        )
        gestopt = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template=gestopt_template,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=False,
            awaiting_confirmation=False,
            created_by_tenant=False,
        )

        activate_schedule_after_mandate(self.mandate)

        gestopt.refresh_from_db()
        self.assertFalse(gestopt.is_active)

    def test_een_botsende_herhaling_stopt_de_rest_niet(self) -> None:
        """Tripwire 1: deze lus draait in de Mollie-webhook.

        Twee wachtende herhalingen, waarvan er een op de partial unique botst
        (er staat al een actieve herhaling op dezelfde template-bestelling).
        Die ene mag de andere niet meenemen en de webhook niet laten vallen;
        anders komt de bevestigmail nooit en weet Mollie van een machtiging waar
        wij niets mee doen.
        """
        from recurring_orders.models import OrderSchedule
        from recurring_orders.models.template import ScheduleTemplate

        botser_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=RUN_DAY,
            pickup_location=self.location,
        )
        # De bezetter: actief en op dezelfde template-bestelling.
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=botser_order,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=True,
            created_by_tenant=False,
        )
        botser = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=botser_order,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )
        goede_template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="direct_debit",
        )
        goede = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template=goede_template,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )

        activate_schedule_after_mandate(self.mandate)

        botser.refresh_from_db()
        goede.refresh_from_db()
        self.assertFalse(botser.is_active)
        self.assertTrue(goede.is_active)

    def test_een_botsing_meldt_zich_bij_de_bakker(self) -> None:
        """Koude blik 31 aug 2026: dit was alleen een logregel.

        De klant heeft betaald en zijn machtiging is geldig, maar deze herhaling
        staat stil en komt daar niet vanzelf uit: de opruimtaak kijkt naar
        openstaande machtigingen, en die van hem is juist geldig geworden.
        Zonder melding ziet niemand het ooit.
        """
        from alerts.models import Alert
        from recurring_orders.models import OrderSchedule

        botser_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=RUN_DAY,
            pickup_location=self.location,
        )
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=botser_order,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=True,
            created_by_tenant=False,
        )
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=botser_order,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )

        activate_schedule_after_mandate(self.mandate)

        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="recurring_schedule_activation_conflict"
            ).exists()
        )

    def test_tweede_herhaling_op_een_geldige_machtiging_loopt_meteen(self) -> None:
        """Is er al betaald, dan valt er niets meer te bevestigen.

        Zonder deze tak bleef de tweede herhaling wachten op een mail die nooit
        meer komt: die hoort bij het mandaat, en dat bestaat al.
        """
        from recurring_orders.models import OrderSchedule
        from recurring_orders.models.template import ScheduleTemplate
        from recurring_orders.services.mandate import start_mandate_for_schedule

        self.mandate.status = DirectDebitMandate.STATUS_VALID
        self.mandate.save(update_fields=["status"])

        tweede_template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="on_account",
        )
        tweede = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template=tweede_template,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=False,
            created_by_tenant=False,
        )

        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            start_mandate_for_schedule(tweede)

        tweede.refresh_from_db()
        self.assertTrue(tweede.is_active)
        tweede_template.refresh_from_db()
        self.assertEqual(tweede_template.payment_method, "direct_debit")

    def test_herhaling_van_een_andere_klant_blijft_af(self) -> None:
        """De activatie mag alleen de eigen klant raken."""
        from customers.models import Customer
        from recurring_orders.models import OrderSchedule
        from recurring_orders.models.template import ScheduleTemplate

        ander = Customer.objects.create(
            tenant=self.tenant,
            name="Iemand anders",
            email="anders@example.com",
            price_category=self.customer.price_category,
        )
        anders_template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=ander,
            pickup_location=self.location,
            payment_method="direct_debit",
        )
        van_ander = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=ander,
            template=anders_template,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )

        activate_schedule_after_mandate(self.mandate)

        van_ander.refresh_from_db()
        self.assertFalse(van_ander.is_active)

    def test_klant_krijgt_een_account_zonder_bruikbaar_wachtwoord(self) -> None:
        ensure_customer_account_for_mandate(self.mandate)

        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        self.assertTrue(account.allows_on_account)
        self.assertEqual(account.invoice_frequency, "monthly")
        self.assertTrue(account.auto_send_invoice)
        self.assertFalse(account.user.has_usable_password())

    def test_bestaand_account_houdt_zijn_gebruiker(self) -> None:
        bestaand = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant
        )
        ensure_customer_account_for_mandate(self.mandate)

        bestaand.refresh_from_db()
        self.assertEqual(bestaand.user_id, self.user.pk)
        self.assertTrue(bestaand.allows_on_account)
        self.assertTrue(bestaand.auto_send_invoice)

    def test_nieuw_account_krijgt_een_factuurdatum(self) -> None:
        """Regressie 13 sep 2026: zonder next_invoice_date pakt generate_invoices hem nooit op."""
        ensure_customer_account_for_mandate(self.mandate)

        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        self.assertIsNotNone(account.next_invoice_date)

    def test_bestaand_account_krijgt_een_factuurdatum(self) -> None:
        """Regressie 13 sep 2026: ook een bestaand account op 'manual' of 'monthly'."""
        for frequentie in ("manual", "monthly"):
            with self.subTest(frequentie):
                CustomerAccount.objects.filter(customer=self.customer).delete()
                bestaand = CustomerAccount.objects.create(
                    user=self.user,
                    customer=self.customer,
                    tenant=self.tenant,
                    invoice_frequency=frequentie,
                )
                CustomerAccount.objects.filter(pk=bestaand.pk).update(next_invoice_date=None)

                ensure_customer_account_for_mandate(self.mandate)

                bestaand.refresh_from_db()
                self.assertEqual(bestaand.invoice_frequency, "monthly")
                self.assertIsNotNone(bestaand.next_invoice_date)

    def test_een_gekozen_factuurdatum_blijft_staan(self) -> None:
        gekozen = date(2026, 6, 1)
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            invoice_frequency="monthly",
            next_invoice_date=gekozen,
        )

        ensure_customer_account_for_mandate(self.mandate)

        account = CustomerAccount.objects.get(customer=self.customer)
        self.assertEqual(account.next_invoice_date, gekozen)

    def test_zonder_machtiging_van_mollie_blijft_de_herhaling_stil(self) -> None:
        """Wel betaald, geen machtiging: dat moet de bakker zien."""
        resultaat = handle_first_payment_paid(self.payment, _mollie_payment(None))

        self.assertEqual(resultaat, ACTIVATE_NO_MANDATE_ID)
        self.mandate.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_FAILED)
        self.assertFalse(self.schedule.is_active)
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="direct_debit_mandate_failed"
            ).exists()
        )

    def test_tweede_webhook_doet_niets(self) -> None:
        handle_first_payment_paid(self.payment, _mollie_payment("mdt_abc"))
        resultaat = handle_first_payment_paid(self.payment, _mollie_payment("mdt_anders"))

        self.assertEqual(resultaat, ACTIVATE_ALREADY)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.mollie_mandate_id, "mdt_abc")

    def test_ingetrokken_machtiging_wordt_niet_hersteld(self) -> None:
        """Misbruikscenario: een late betaling mag een intrekking niet ongedaan maken."""
        self.mandate.status = DirectDebitMandate.STATUS_REVOKED
        self.mandate.save(update_fields=["status"])

        resultaat = activate_mandate(self.payment, _mollie_payment("mdt_abc"))

        self.assertEqual(resultaat, ACTIVATE_ALREADY)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_gewone_order_raakt_nooit_een_machtiging(self) -> None:
        losse_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        losse_payment = Payment.objects.create(
            order=losse_order,
            amount=Decimal("5.00"),
            status="paid",
            mollie_payment_id="tr_los1",
        )
        self.assertFalse(is_mandate_first_order(losse_order))
        self.assertIsNone(getattr(losse_payment, "mandate_request", None))

    def test_eerste_machtiging_order_wordt_herkend(self) -> None:
        self.assertTrue(is_mandate_first_order(self.eerste_order))
