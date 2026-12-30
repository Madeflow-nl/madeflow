"""Open webshoporder opvragen en laten vervallen (docs/features/checkout-post.md, punt 5)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderStatusLog
from orders.services.open_order import (
    BETAALD,
    OPEN,
    VERVALLEN,
    datum_voorbij,
    is_webshoporder,
    laat_open_order_vervallen,
    open_order_stand,
    toestand_van,
    zoek_webshoporder,
)
from payments.models import Payment

_CLIENT = "payments.services.MollieClient"


def _mollie(status: str = "open", *, is_cancelable: bool = True) -> MagicMock:
    betaling = MagicMock()
    betaling.status = status
    betaling.is_cancelable = is_cancelable
    betaling.checkout_url = "https://mollie.test/checkout/tr_1"
    return betaling


class _Opzet(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 14, 12, 0, 0)  # woensdag, vóór de bezorgdag 15 okt

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_dummy"
        self.tenant.save(update_fields=["mollie_api_key"])

    def _order(
        self,
        status: str = "pending",
        *,
        tenant: Tenant | None = None,
        created_via: str = "webshop",
        payment_method: str = "mollie",
    ) -> Order:
        tenant = tenant or self.tenant
        klant = (
            self.customer
            if tenant == self.tenant
            else Customer.objects.create(tenant=tenant, name="B", email="b@example.com")
        )
        return Order.objects.create(
            tenant=tenant,
            customer=klant,
            status=status,
            payment_method=payment_method,
            created_via=created_via,
            order_date=timezone.now(),
            total=Decimal("12.95"),
            delivery_date=date(2026, 10, 15),
            fulfilment_type="delivery",
        )

    def _betaling(self, order: Order, mollie_id: str = "tr_1") -> Payment:
        return Payment.objects.create(
            order=order, amount=Decimal("12.95"), status="pending", mollie_payment_id=mollie_id
        )


class ToestandEnZoekenTests(_Opzet):
    def test_toestand_van_per_status(self) -> None:
        for status, toestand in (
            ("pending", OPEN),
            ("failed", OPEN),
            ("ready_shipping", BETAALD),
            ("cancelled", VERVALLEN),
        ):
            with self.subTest(status=status):
                self.assertEqual(toestand_van(Order(status=status)), toestand)

    def test_zoek_alleen_eigen_webshoporder_met_mollie(self) -> None:
        eigen = self._order()
        self.assertEqual(zoek_webshoporder(str(eigen.tracking_token), self.tenant), eigen)
        for order in (
            self._order(tenant=self.other_tenant),
            self._order(created_via="backoffice"),
            self._order(payment_method="on_account"),
        ):
            with self.subTest(order=order.pk):
                self.assertIsNone(zoek_webshoporder(str(order.tracking_token), self.tenant))


@patch(_CLIENT)
class OpenOrderStandTests(_Opzet):
    def test_pending_is_open_met_betaallink(self, client_cls: MagicMock) -> None:
        order = self._order("pending")
        self._betaling(order)
        client_cls.return_value.payments.get.return_value = _mollie()
        stand = open_order_stand(str(order.tracking_token), self.tenant)
        assert stand is not None
        self.assertEqual(stand.toestand, OPEN)
        self.assertEqual(stand.checkout_url, "https://mollie.test/checkout/tr_1")
        self.assertEqual(stand.totaal, Decimal("12.95"))

    def test_failed_is_open_zonder_mollie_aanroep(self, client_cls: MagicMock) -> None:
        order = self._order("failed")
        stand = open_order_stand(str(order.tracking_token), self.tenant)
        assert stand is not None
        self.assertEqual(stand.toestand, OPEN)
        self.assertIsNone(stand.checkout_url)
        client_cls.return_value.payments.get.assert_not_called()

    def test_betaald_en_vervallen(self, client_cls: MagicMock) -> None:
        for status, toestand in (
            ("processing", BETAALD),
            ("completed", BETAALD),
            ("cancelled", VERVALLEN),
            ("refunded", VERVALLEN),
        ):
            with self.subTest(status=status):
                order = self._order(status)
                stand = open_order_stand(str(order.tracking_token), self.tenant)
                assert stand is not None
                self.assertEqual(stand.toestand, toestand)

    def test_oude_order_blijft_open_niets_geannuleerd(self, client_cls: MagicMock) -> None:
        order = self._order("pending")
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=2))
        self._betaling(order)
        client_cls.return_value.payments.get.return_value = _mollie()
        stand = open_order_stand(str(order.tracking_token), self.tenant)
        assert stand is not None
        self.assertEqual((stand.toestand, stand.datum_voorbij), (OPEN, False))
        self.assertEqual(stand.checkout_url, "https://mollie.test/checkout/tr_1")
        client_cls.return_value.payments.delete.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_datum_voorbij_open_zonder_betaallink(self, client_cls: MagicMock) -> None:
        for status in ("pending", "failed"):
            with self.subTest(status=status):
                order = self._order(status)
                Order.objects.filter(pk=order.pk).update(delivery_date=date(2026, 10, 13))
                stand = open_order_stand(str(order.tracking_token), self.tenant)
                assert stand is not None
                self.assertEqual((stand.toestand, stand.datum_voorbij), (OPEN, True))
                self.assertIsNone(stand.checkout_url)
        client_cls.return_value.payments.get.assert_not_called()

    def test_datum_voorbij_volgt_de_bestelgrens(self, client_cls: MagicMock) -> None:
        # Bevroren op woensdag 14 okt 12:00. Grens "vóór HH:MM, N dagen ervoor".
        for grens, dagen, dag, verwacht in (
            (time(18, 0), 2, date(2026, 10, 16), False),  # grens is vandaag 18:00
            (time(18, 0), 2, date(2026, 10, 15), True),  # grens was di 18:00
            (time(11, 0), 2, date(2026, 10, 16), True),  # grens was vandaag 11:00
            (time(11, 0), 2, date(2026, 10, 17), False),
            (None, 2, date(2026, 10, 14), False),  # geen tijd: alleen de dag zelf telt
        ):
            with self.subTest(grens=grens, dag=dag):
                self.tenant.cutoff_time = grens
                self.tenant.order_cutoff_days = dagen
                self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
                order = self._order("pending")
                Order.objects.filter(pk=order.pk).update(delivery_date=dag)
                order = Order.objects.select_related("tenant").get(pk=order.pk)
                self.assertEqual(datum_voorbij(order), verwacht)

    def test_datum_voorbij_account_met_kortere_termijn(self, client_cls: MagicMock) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        CustomerAccount.objects.create(
            user=User.objects.create_user("klant", "k@example.com", "x-Geheim-123"),
            customer=self.customer,
            tenant=self.tenant,
            order_cutoff_days_override=0,
        )
        order = self._order("pending")
        Order.objects.filter(pk=order.pk).update(delivery_date=date(2026, 10, 15))
        order = Order.objects.select_related("tenant", "customer").get(pk=order.pk)
        self.assertFalse(datum_voorbij(order))

    def test_gast_op_adres_van_klant_met_strengere_grens_mag_betalen(
        self, client_cls: MagicMock
    ) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        # Bestaande klant (horeca) met 3 dagen; de gast bestelde met de 2 van de tenant.
        CustomerAccount.objects.create(
            user=User.objects.create_user("horeca", "h@example.com", "x-Geheim-123"),
            customer=self.customer,
            tenant=self.tenant,
            order_cutoff_days_override=3,
        )
        order = self._order("failed")
        Order.objects.filter(pk=order.pk).update(delivery_date=date(2026, 10, 16))
        order = Order.objects.select_related("tenant", "customer").get(pk=order.pk)
        self.assertFalse(datum_voorbij(order))

    def test_datum_voorbij_alleen_webshop_en_afhaaldag_telt(self, client_cls: MagicMock) -> None:
        backoffice = self._order(created_via="backoffice")
        Order.objects.filter(pk=backoffice.pk).update(delivery_date=date(2026, 10, 1))
        backoffice.refresh_from_db()
        self.assertFalse(datum_voorbij(backoffice))
        afhalen = self._order()
        Order.objects.filter(pk=afhalen.pk).update(
            delivery_date=None, pickup_date=date(2026, 10, 13)
        )
        afhalen.refresh_from_db()
        self.assertTrue(datum_voorbij(afhalen))

    def test_is_webshoporder_ook_van_voor_created_via(self, client_cls: MagicMock) -> None:
        for via, methode, token, verwacht in (
            ("webshop", "mollie", True, True),
            ("", "mollie", True, True),
            ("", "mollie", False, False),
            ("", "cod", True, False),
            ("backoffice", "mollie", True, False),
        ):
            with self.subTest(via=via, methode=methode, token=token):
                order = self._order(created_via=via or "webshop", payment_method=methode)
                Order.objects.filter(pk=order.pk).update(
                    created_via=via, tracking_token=order.tracking_token if token else None
                )
                order.refresh_from_db()
                self.assertEqual(is_webshoporder(order), verwacht)

    def test_vandaag_is_niet_voorbij(self, client_cls: MagicMock) -> None:
        order = self._order("failed")
        Order.objects.filter(pk=order.pk).update(delivery_date=date(2026, 10, 14))
        stand = open_order_stand(str(order.tracking_token), self.tenant)
        assert stand is not None
        self.assertFalse(stand.datum_voorbij)

    def test_niet_gevonden(self, client_cls: MagicMock) -> None:
        andere = self._order(tenant=self.other_tenant)
        kassa = self._order(created_via="pos")
        rembours = self._order(payment_method="cod")
        for token in (str(andere.tracking_token), str(kassa.tracking_token), "onzin", ""):
            with self.subTest(token=token):
                self.assertIsNone(open_order_stand(token, self.tenant))
        self.assertIsNone(open_order_stand(str(rembours.tracking_token), self.tenant))


@patch(_CLIENT)
class LaatVervallenTests(_Opzet):
    def test_annuleerbaar_mollie_delete_en_order_cancelled(self, client_cls: MagicMock) -> None:
        order = self._order("pending")
        betaling = self._betaling(order)
        client = client_cls.return_value
        client.payments.get.return_value = _mollie("open", is_cancelable=True)
        mail.outbox.clear()
        self.assertEqual(
            laat_open_order_vervallen(str(order.tracking_token), self.tenant), VERVALLEN
        )
        client.payments.delete.assert_called_once_with("tr_1")
        order.refresh_from_db()
        betaling.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(betaling.status, "cancelled")
        self.assertEqual(mail.outbox, [])
        self.assertEqual(OrderStatusLog.objects.get(order=order).via, "webshop")
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="webshop_order_vervallen", target_id=order.pk
            ).exists()
        )

    def test_betaalde_bijbetaling_geeft_alert(self, client_cls: MagicMock) -> None:
        """Alleen de bijbetaling betaald en dan "Aanpassen": geld verdwijnt niet stil."""
        from alerts.models import Alert

        order = self._order("pending")
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_mod",
            amount=Decimal("9.00"),
            status="paid",
            purpose=Payment.PURPOSE_MODIFICATION,
        )
        self.assertEqual(
            laat_open_order_vervallen(str(order.tracking_token), self.tenant), VERVALLEN
        )
        self.assertTrue(
            Alert.objects.filter(
                alert_type="payment_without_order_activation", related_object_id=order.pk
            ).exists()
        )

    def test_niet_annuleerbaar_order_vervalt_toch(self, client_cls: MagicMock) -> None:
        order = self._order("pending")
        betaling = self._betaling(order)
        client = client_cls.return_value
        client.payments.get.return_value = _mollie("open", is_cancelable=False)
        self.assertEqual(
            laat_open_order_vervallen(str(order.tracking_token), self.tenant), VERVALLEN
        )
        client.payments.delete.assert_not_called()
        order.refresh_from_db()
        betaling.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(betaling.status, "pending")  # de webhook rondt hem af

    def test_failed_vervalt_zonder_mollie(self, client_cls: MagicMock) -> None:
        order = self._order("failed")
        self.assertEqual(
            laat_open_order_vervallen(str(order.tracking_token), self.tenant), VERVALLEN
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        client_cls.return_value.payments.get.assert_not_called()
        logs = OrderStatusLog.objects.filter(order=order).order_by("pk")
        self.assertEqual(
            [(log.old_status, log.new_status, log.via) for log in logs],
            [("failed", "pending", "webshop"), ("pending", "cancelled", "webshop")],
        )

    def test_mollie_zegt_betaald_niets_gewijzigd(self, client_cls: MagicMock) -> None:
        order = self._order("pending")
        self._betaling(order)
        client = client_cls.return_value
        client.payments.get.return_value = _mollie("paid", is_cancelable=False)
        self.assertEqual(laat_open_order_vervallen(str(order.tracking_token), self.tenant), BETAALD)
        client.payments.delete.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.assertFalse(ActivityLog.objects.filter(action="webshop_order_vervallen").exists())

    def test_mollie_onbereikbaar_niets_gewijzigd(self, client_cls: MagicMock) -> None:
        from mollie.api.error import Error as MollieError

        order = self._order("pending")
        self._betaling(order)
        client_cls.return_value.payments.get.side_effect = MollieError("timeout")
        with self.assertRaises(MollieError):
            laat_open_order_vervallen(str(order.tracking_token), self.tenant)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_betaalde_order_geweigerd_zonder_refund(self, client_cls: MagicMock) -> None:
        order = self._order("processing")
        self.assertEqual(laat_open_order_vervallen(str(order.tracking_token), self.tenant), BETAALD)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        client_cls.return_value.payments.refunds.create.assert_not_called()

    def test_al_vervallen_is_idempotent(self, client_cls: MagicMock) -> None:
        order = self._order("cancelled")
        self.assertEqual(
            laat_open_order_vervallen(str(order.tracking_token), self.tenant), VERVALLEN
        )
        self.assertFalse(OrderStatusLog.objects.filter(order=order).exists())

    def test_andere_tenant_niets_gewijzigd(self, client_cls: MagicMock) -> None:
        order = self._order("pending", tenant=self.other_tenant)
        self.assertIsNone(laat_open_order_vervallen(str(order.tracking_token), self.tenant))
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_herinnering_pakt_hem_niet_meer(self, client_cls: MagicMock) -> None:
        from notifications.management.commands.send_order_reminders import Command

        order = self._order("failed")
        Order.objects.filter(pk=order.pk).update(
            payment_failed_at=timezone.now() - timedelta(days=2)
        )
        selectie = Command()._get_payment_reminder_orders(timezone.now(), self.tenant)
        self.assertIn(order, list(selectie))
        laat_open_order_vervallen(str(order.tracking_token), self.tenant)
        selectie = Command()._get_payment_reminder_orders(timezone.now(), self.tenant)
        self.assertNotIn(order, list(selectie))
