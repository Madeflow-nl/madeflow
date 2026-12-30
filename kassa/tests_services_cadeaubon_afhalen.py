"""Cadeaubon buiten Verkoop en tafel: "Nieuwe bestelling" weigert, Afhalen print de bon.

Koude blik ronde 2, punt 3: een bon in een bestelling voor later of een afhaalbestelling kreeg
geen betaald-scherm en geen print, en zonder e-mailadres kreeg de klant de code nooit.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from kassa.models_bonprinter import BonPrinter, PrintJob, PrintRoute
from kassa.services.cadeaubon import wissel_cadeaubon_in_bij_afhalen
from kassa.services.checkout import place_order_for_later
from kassa.services.kassaprint import cadeaubonnen_na_afhalen
from kassa.services.pickup import PickupSettleError, settle_pickup
from kassa.services.printopdracht import CADEAUBON
from orders.models import Order, OrderLine, PickupLocation
from payments.models import Payment
from vouchers.models import GiftVoucher
from vouchers.services.issuance import vouchers_for_order
from vouchers.services.sale_guard import SALE_NOT_FOR_LATER, VoucherSaleError
from vouchers.tests_hulp import maak_bon, maak_bonproduct, zet_bonnen_aan


class _Opzet(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.bon = maak_bonproduct(self.tenant, self.price_category, "25.00")
        self.printer = BonPrinter.objects.create(tenant=self.tenant, naam="Balie")
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=None, printer=self.printer)

    def _bonjobs(self) -> int:
        return int(PrintJob.objects.for_tenant(self.tenant).filter(soort=CADEAUBON).count())

    def _afhaalorder(self) -> Order:
        """Een afhaalbestelling met een bon, betalen bij afhalen, zonder e-mailadres."""
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal("25.00"),
            total_tax=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.bon,
            quantity=1,
            unit_price=Decimal("25.00"),
            total_price=Decimal("25.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0"),
        )
        return order


class NieuweBestellingTests(FrozenTimeMixin, _Opzet):
    def _data(self) -> dict[str, object]:
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        return {
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "new_customer_name": "",
            "new_customer_email": "",
            "new_customer_phone": "",
            "fulfilment_type": "pickup",
            "pickup_date": timezone.localdate() + timedelta(days=2),
            "pickup_location": locatie.pk,
            "pickup_time_start": "",
            "delivery_date": None,
            "address_1": "",
            "postcode": "",
            "city": "",
            "lines": [{"product_id": self.bon.pk, "quantity": 1}],
            "payment": "contant",
            "idempotency_key": uuid4(),
        }

    def test_bon_in_een_bestelling_voor_later_wordt_geweigerd(self) -> None:
        with self.assertRaises(VoucherSaleError) as ctx:
            place_order_for_later(tenant=self.tenant, data=self._data())
        self.assertEqual(ctx.exception.source_message, SALE_NOT_FOR_LATER)
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())
        self.assertFalse(GiftVoucher.objects.for_tenant(self.tenant).exists())

    def test_zonder_cadeaubonnen_gaat_het_product_zoals_voorheen(self) -> None:
        self.tenant.gift_vouchers_enabled = False
        self.tenant.save(update_fields=["gift_vouchers_enabled"])
        order = place_order_for_later(tenant=self.tenant, data=self._data()).order
        self.assertEqual(order.status, "processing")


class AfhalenTests(_Opzet):
    def test_afgehaald_en_betaald_print_de_bon_een_keer(self) -> None:
        order = self._afhaalorder()
        settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="contant"
        )
        self.assertEqual(len(vouchers_for_order(order)), 1)
        cadeaubonnen_na_afhalen(tenant=self.tenant, order=order)
        cadeaubonnen_na_afhalen(tenant=self.tenant, order=order)
        self.assertEqual(self._bonjobs(), 1)

    def test_zonder_cadeaubonnen_geen_print(self) -> None:
        order = self._afhaalorder()
        self.tenant.gift_vouchers_enabled = False
        self.tenant.save(update_fields=["gift_vouchers_enabled"])
        self.assertIsNone(cadeaubonnen_na_afhalen(tenant=self.tenant, order=order))


@override_settings(ALLOWED_HOSTS=["*"])
class AfhalenViewTests(_Opzet):
    def test_afrekenen_bij_afhalen_print_de_bon(self) -> None:
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()
        kassier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassa1", password="pw")
        order = self._afhaalorder()
        resp = client.post(
            "/api/pickup/settle/",
            data=json.dumps(
                {"order_id": order.pk, "action": "settle_and_pickup", "method": "contant"}
            ),
            content_type="application/json",
            HTTP_HOST="kassa.testbakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._bonjobs(), 1)


CODE = "7K2M-9XQP-4HTD"


class InwisselenBijAfhalenTests(_Opzet):
    """COMMIT_11: een afhaalbestelling (deels) met een bon betalen."""

    def _afhaal(self, totaal: str = "18.50", tenant: Tenant | None = None) -> Order:
        tenant = tenant or self.tenant
        return Order.objects.create(
            tenant=tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal(totaal),
        )

    def test_bon_dekt_alles_rondt_af_als_afgehaald(self) -> None:
        bon = maak_bon(self.tenant, CODE, "25.00")
        order = self._afhaal()
        uit = wissel_cadeaubon_in_bij_afhalen(
            tenant=self.tenant, actor=self.user, order_id=order.pk, code=CODE
        )
        order.refresh_from_db()
        self.assertTrue(uit["klaar"])
        self.assertEqual(uit["bon_saldo"], "6.50")
        self.assertEqual((order.status, order.payment_method), ("completed", "cadeaubon"))
        self.assertTrue(order.is_paid)
        bon.refresh_from_db()
        self.assertEqual(bon.balance, Decimal("6.50"))

    def test_bon_plus_contant_leest_als_betaald(self) -> None:
        maak_bon(self.tenant, CODE, "10.00")
        order = self._afhaal()
        uit = wissel_cadeaubon_in_bij_afhalen(
            tenant=self.tenant, actor=self.user, order_id=order.pk, code=CODE
        )
        self.assertFalse(uit["klaar"])
        self.assertEqual(uit["openstaand"], "8.50")
        settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="contant"
        )
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_method), ("completed", "contant"))
        self.assertTrue(order.is_paid)

    def test_weigert_bij_geld_onderweg(self) -> None:
        maak_bon(self.tenant, CODE, "25.00")
        order = self._afhaal()
        Payment.objects.create(
            order=order,
            method="pointofsale",
            amount=Decimal("18.50"),
            status="pending",
            mollie_payment_id="tr_onderweg",
        )
        with self.assertRaises(PickupSettleError):
            wissel_cadeaubon_in_bij_afhalen(
                tenant=self.tenant, actor=self.user, order_id=order.pk, code=CODE
            )
        self.assertFalse(order.payments.filter(method="cadeaubon").exists())

    def test_afhaalorder_van_een_andere_bakkerij_is_niet_gevonden(self) -> None:
        maak_bon(self.tenant, CODE, "25.00")
        order = self._afhaal(tenant=self.other_tenant)
        with self.assertRaises(PickupSettleError):
            wissel_cadeaubon_in_bij_afhalen(
                tenant=self.tenant, actor=self.user, order_id=order.pk, code=CODE
            )

    def test_afgehaalde_bestelling_staat_niet_meer_open(self) -> None:
        maak_bon(self.tenant, CODE, "25.00")
        order = self._afhaal()
        Order.objects.filter(pk=order.pk).update(status="completed")
        with self.assertRaises(PickupSettleError):
            wissel_cadeaubon_in_bij_afhalen(
                tenant=self.tenant, actor=self.user, order_id=order.pk, code=CODE
            )


class AfhalenInDelenTests(_Opzet):
    """Voorwaarde COMMIT_11: in delen betaald bleef een cod-afhaalorder op cod (las onbetaald)."""

    def test_deel_contant_en_rest_pin_zet_de_betaalwijze(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal("10.00"),
        )
        settle_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            action="settle_and_pickup",
            method="contant",
            amount=Decimal("4.00"),
        )
        settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="pin"
        )
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_method), ("completed", "pin"))
        self.assertTrue(order.is_paid)


@override_settings(ALLOWED_HOSTS=["*"])
class InwisselenBijAfhalenApiTests(_Opzet):
    def test_inwisselen_met_order_id_via_de_api(self) -> None:
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()
        kassier = User.objects.create_user(username="kassa2", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassa2", password="pw")
        maak_bon(self.tenant, CODE, "25.00")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal("18.50"),
        )
        saldo = client.post(
            "/api/cadeaubon/saldo/",
            data=json.dumps({"code": CODE, "order_id": order.pk}),
            content_type="application/json",
            HTTP_HOST="kassa.testbakkerij.nl",
        )
        self.assertEqual(saldo.status_code, 200, saldo.content)
        resp = client.post(
            "/api/cadeaubon/inwisselen/",
            data=json.dumps({"order_id": order.pk, "code": CODE, "amount": "18.50"}),
            content_type="application/json",
            HTTP_HOST="kassa.testbakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.json()["klaar"])
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")


class KoudeBlikRonde3Tests(_Opzet):
    """Koude blik ronde 3: bontegoed niet contant terug, en de bonprint ook na de terminal."""

    def test_verlagen_onder_het_bondeel_wordt_geweigerd(self) -> None:
        from kassa.services.afhaal_edit import (
            VOUCHER_PAID_NO_REFUND,
            AfhaalEditError,
            update_pickup_order_lines,
        )
        from vouchers.tests_hulp import maak_product

        coupe = maak_product(self.tenant, self.price_category, self.vat_laag, "6.50")
        taart = maak_product(self.tenant, self.price_category, self.vat_laag, "12.00")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal("18.50"),
        )
        regels = [
            OrderLine.objects.create(
                order=order,
                product=p,
                quantity=1,
                unit_price=Decimal(prijs),
                total_price=Decimal(prijs),
                tax_rate=Decimal("0.09"),
            )
            for p, prijs in ((coupe, "6.50"), (taart, "12.00"))
        ]
        maak_bon(self.tenant, CODE, "10.00")
        wissel_cadeaubon_in_bij_afhalen(
            tenant=self.tenant, actor=self.user, order_id=order.pk, code=CODE
        )
        with self.assertRaises(AfhaalEditError) as ctx:
            update_pickup_order_lines(
                tenant=self.tenant,
                order_id=order.pk,
                lines=[{"line_id": regels[0].pk, "quantity": 1}],
            )
        self.assertEqual(str(ctx.exception), VOUCHER_PAID_NO_REFUND)
        self.assertEqual(order.lines.count(), 2)

    def test_afhalen_via_de_terminal_print_de_bon(self) -> None:
        from orders.services.order_creation_flow import finalize_kassa_pickup_after_payment

        order = self._afhaalorder()
        Order.objects.filter(pk=order.pk).update(kassa_settle_on_payment=True)
        Payment.objects.create(
            order=order,
            method="pointofsale",
            amount=Decimal("25.00"),
            status="paid",
            paid_at=timezone.now(),
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(finalize_kassa_pickup_after_payment(order))
        self.assertEqual(len(vouchers_for_order(order)), 1)
        self.assertEqual(self._bonjobs(), 1)


class ContantTerugNaVerlagenBuitenDeKassaTests(_Opzet):
    """Koude blik trein, middel 1: verlaagd in de backoffice, daarna 'Contant terug' aan de kassa."""

    def test_contant_terug_weigert_bij_een_bondeel(self) -> None:
        from uuid import uuid4

        from kassa.services.afhaal_edit import (
            VOUCHER_PAID_NO_REFUND,
            AfhaalEditError,
            record_pickup_cash_refund,
        )

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal("18.50"),
        )
        maak_bon(self.tenant, CODE, "10.00")
        wissel_cadeaubon_in_bij_afhalen(
            tenant=self.tenant, actor=self.user, order_id=order.pk, code=CODE
        )
        Order.objects.filter(pk=order.pk).update(total=Decimal("6.50"))  # backoffice verlaagde
        order.refresh_from_db()
        with self.assertRaises(AfhaalEditError) as ctx:
            record_pickup_cash_refund(
                tenant=self.tenant,
                order_id=order.pk,
                expected_refund=order.refund_due,
                idempotency_key=uuid4(),
            )
        self.assertEqual(str(ctx.exception), VOUCHER_PAID_NO_REFUND)
        self.assertFalse(order.payments.filter(refunds__metadata__method="contant").exists())
