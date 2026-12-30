"""Tests voor ``set_aside_pin_payment``: een pinpoging opzij zetten.

Opzij zetten is de uitweg voor een pinopdracht die bij Mollie niet in te trekken is
(``is_cancelable`` staat voor ``pointofsale`` vanaf seconde nul op False). De betaling
blijft daarbij bewust op ``pending`` staan, zodat de webhook hem alsnog kan afronden
als er tegen de verwachting in toch geld binnenkomt.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from kassa.services.pin_sale import PinSaleError, set_aside_pin_payment
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import Payment
from payments.services_terminal import POS_METHOD


class SetAsidePinPaymentTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.order = self._order(self.tenant, self.customer, self.location)
        self.payment = self._pos_payment(self.order)

    def _order(self, tenant: Tenant, customer: Customer, location: PickupLocation) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_location=location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def _pos_payment(self, order: Order, **overrides: Any) -> Payment:
        kwargs: dict[str, Any] = {
            "order": order,
            "amount": order.total,
            "status": "pending",
            "method": POS_METHOD,
            "mollie_payment_id": f"tr_pos_{order.pk}",
        }
        kwargs.update(overrides)
        return Payment.objects.create(**kwargs)

    def test_lopende_pinpoging_wordt_opzij_gezet(self) -> None:
        result = set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

        assert result is not None
        self.assertEqual(result.pk, self.payment.pk)
        self.payment.refresh_from_db()
        self.assertIsNotNone(self.payment.pos_set_aside_at)

    def test_betaling_blijft_pending_zodat_de_webhook_hem_nog_kan_afronden(self) -> None:
        set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    def test_opzij_zetten_wordt_gelogd(self) -> None:
        set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="kassa_pinpoging_opzij_gezet", target_id=self.order.pk
            ).exists()
        )

    def test_tweede_aanroep_is_idempotent_en_logt_niet_opnieuw(self) -> None:
        first = set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)
        assert first is not None
        eerste_moment = first.pos_set_aside_at

        set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.pos_set_aside_at, eerste_moment)
        self.assertEqual(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="kassa_pinpoging_opzij_gezet"
            ).count(),
            1,
        )

    def test_zonder_lopende_pinpoging_geen_fout(self) -> None:
        self.payment.delete()

        self.assertIsNone(set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk))

    def test_betaalde_betaling_wordt_nooit_opzij_gezet(self) -> None:
        self.payment.status = "paid"
        self.payment.paid_at = timezone.now()
        self.payment.save(update_fields=["status", "paid_at"])

        with self.assertRaises(PinSaleError):
            set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

        self.payment.refresh_from_db()
        self.assertIsNone(self.payment.pos_set_aside_at)

    def test_al_dode_betaling_geeft_geen_fout(self) -> None:
        """Koude blik 22 aug: een fout hier blokkeerde de enige uitweg van de kassier.

        Is de poging al weggedrukt op het apparaat (`cancelled`) of opgeruimd omdat hij
        verliep (`expired`), dan valt er niets opzij te zetten. Dat is geen fout: de
        aanroeper moet gewoon doorlopen, anders blijft bij een afhaalorder de
        settle-marker staan en kan een latere betaling die stil afronden.
        """
        for dood in ("cancelled", "expired", "failed"):
            with self.subTest(status=dood):
                self.payment.status = dood
                self.payment.pos_set_aside_at = None
                self.payment.save(update_fields=["status", "pos_set_aside_at"])

                result = set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

                assert result is not None
                self.assertEqual(result.pk, self.payment.pk)
                self.payment.refresh_from_db()
                self.assertIsNone(self.payment.pos_set_aside_at)  # niets te markeren

    def test_terugbetaalde_betaling_wordt_nooit_opzij_gezet(self) -> None:
        self.payment.status = "refunded"
        self.payment.save(update_fields=["status"])

        with self.assertRaises(PinSaleError):
            set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

    def test_volledig_voldane_order_wordt_geweigerd(self) -> None:
        # Een tweede, betaalde betaling dekt het hele bedrag: er staat niets meer open.
        self._pos_payment(
            self.order,
            status="paid",
            paid_at=timezone.now(),
            mollie_payment_id="tr_pos_voldaan",
        )

        with self.assertRaises(PinSaleError):
            set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

        self.payment.refresh_from_db()
        self.assertIsNone(self.payment.pos_set_aside_at)

    def test_deels_vooruitbetaalde_order_met_restant_mag_wel(self) -> None:
        # Afhaalorder die al deels online is voldaan; de pin loopt voor het restant.
        Payment.objects.create(
            order=self.order,
            amount=Decimal("5.00"),
            status="paid",
            paid_at=timezone.now(),
            method="ideal",
            mollie_payment_id="tr_online_deel",
        )

        result = set_aside_pin_payment(tenant=self.tenant, order_id=self.order.pk)

        assert result is not None
        self.assertEqual(result.pk, self.payment.pk)

    def test_order_van_andere_tenant_wordt_geweigerd(self) -> None:
        other_location = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere")
        other_order = self._order(self.other_tenant, self.other_customer, other_location)
        other_payment = self._pos_payment(other_order)

        with self.assertRaises(PinSaleError):
            set_aside_pin_payment(tenant=self.tenant, order_id=other_order.pk)

        other_payment.refresh_from_db()
        self.assertIsNone(other_payment.pos_set_aside_at)

    def test_onbekende_order_wordt_geweigerd(self) -> None:
        with self.assertRaises(PinSaleError):
            set_aside_pin_payment(tenant=self.tenant, order_id=999999)
