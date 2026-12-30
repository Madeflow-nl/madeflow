"""Tests voor de kassa-retour (COMMIT_4): service, serializer en view."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, RequestFactory, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase
from kassa.serializers import RetourSerializer
from kassa.services.retour import process_retour
from orders.models import Order


def _counter_order(tenant: object, customer: object, **kwargs: object) -> Order:
    defaults: dict[str, object] = {
        "tenant": tenant,
        "customer": customer,
        "status": "completed",
        "fulfilment_type": "counter",
        "created_via": "kassa",
        "order_date": timezone.now(),
        "total": Decimal("10.00"),
    }
    defaults.update(kwargs)
    return Order.objects.create(**defaults)


def _brood(tenant: Any, vat: Any, order: Order) -> None:
    from orders.models import OrderLine
    from products.models import Product

    product = Product.objects.create(tenant=tenant, name="Brood", sku="RG1", vat_category=vat)
    OrderLine.objects.create(
        order=order,
        product=product,
        quantity=1,
        unit_price=Decimal("9.17"),
        total_price=Decimal("9.17"),
        total_tax=Decimal("0.83"),
        tax_rate=Decimal("0.0900"),
    )


class RetourServiceTests(MadeFlowTestCase):
    """Fail-closed service-laag: process_retour."""

    def setUp(self) -> None:
        super().setUp()
        self.order = _counter_order(self.tenant, self.customer)

    def test_contant_refunds_and_logs(self) -> None:
        result = process_retour(
            tenant=self.tenant,
            order_id=self.order.pk,
            reden="Verkeerd aangeslagen",
            refund_methode="contant",
            actor=self.user,
        )
        self.order.refresh_from_db()
        self.assertEqual(result.status, "refunded")
        self.assertEqual(self.order.status, "refunded")
        self.assertTrue(
            AuditLog.objects.filter(action="kassa_retour", target_id=self.order.pk).exists()
        )

    def test_already_refunded_raises(self) -> None:
        process_retour(
            tenant=self.tenant,
            order_id=self.order.pk,
            reden="Eerste keer",
            refund_methode="contant",
        )
        with self.assertRaises(ValueError):
            process_retour(
                tenant=self.tenant,
                order_id=self.order.pk,
                reden="Tweede keer",
                refund_methode="contant",
            )

    def test_empty_reden_raises(self) -> None:
        with self.assertRaises(ValueError):
            process_retour(
                tenant=self.tenant,
                order_id=self.order.pk,
                reden="   ",
                refund_methode="contant",
            )

    def test_non_counter_order_raises(self) -> None:
        pickup = _counter_order(
            self.tenant, self.customer, fulfilment_type="pickup", pickup_date=timezone.localdate()
        )
        with self.assertRaises(ValueError):
            process_retour(
                tenant=self.tenant,
                order_id=pickup.pk,
                reden="Mag niet",
                refund_methode="contant",
            )

    def test_mollie_without_payment_raises(self) -> None:
        with self.assertRaises(ValueError):
            process_retour(
                tenant=self.tenant,
                order_id=self.order.pk,
                reden="QR terug",
                refund_methode="mollie",
            )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")  # geen state-change


@override_settings(ALLOWED_HOSTS=["*"])
class RetourSerializerTests(MadeFlowTestCase):
    """Buitendeur-laag: RetourSerializer."""

    def setUp(self) -> None:
        super().setUp()
        self.order = _counter_order(self.tenant, self.customer)
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _serializer(self, **overrides: object) -> RetourSerializer:
        data: dict[str, object] = {
            "order_id": self.order.pk,
            "reden": "Verkeerd aangeslagen",
            "refund_methode": "contant",
        }
        data.update(overrides)
        return RetourSerializer(data=data, context={"request": self.request})

    def test_valid_contant(self) -> None:
        s = self._serializer()
        self.assertTrue(s.is_valid(), s.errors)

    def test_empty_reden_invalid(self) -> None:
        s = self._serializer(reden="   ")
        self.assertFalse(s.is_valid())
        self.assertIn("reden", s.errors)

    def test_non_counter_order_invalid(self) -> None:
        pickup = _counter_order(
            self.tenant, self.customer, fulfilment_type="pickup", pickup_date=timezone.localdate()
        )
        s = self._serializer(order_id=pickup.pk)
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_mollie_without_payment_invalid(self) -> None:
        s = self._serializer(refund_methode="mollie")
        self.assertFalse(s.is_valid())
        self.assertIn("refund_methode", s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class RetourViewTests(MadeFlowTestCase):
    """View-laag: permissie + happy path via het endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.order = _counter_order(self.tenant, self.customer)
        self.cashier = User.objects.create_user(username="kassaretour", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassaretour", password="pw")

    def _payload(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "order_id": self.order.pk,
            "reden": "Verkeerd aangeslagen",
            "refund_methode": "contant",
        }
        data.update(overrides)
        return data

    def test_cashier_retour_ok(self) -> None:
        resp = self.cashier_client.post(
            "/api/retour/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "refunded")

    def test_empty_reden_400(self) -> None:
        resp = self.cashier_client.post(
            "/api/retour/",
            data=json.dumps(self._payload(reden="   ")),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 400)

    def test_non_cashier_forbidden(self) -> None:
        User.objects.create_user(username="noroleretour", password="pw")  # noqa: S106
        client = Client()
        client.login(username="noroleretour", password="pw")
        resp = client.post(
            "/api/retour/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 403)


class RetourGefactureerdTests(MadeFlowTestCase):
    """Een gefactureerde kassa-verkoop gaat niet via retour (factuur bleef anders betaald staan)."""

    def setUp(self) -> None:
        super().setUp()
        from orders.services.invoice_service import create_invoice_for_order

        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        self.order = _counter_order(
            self.tenant, self.customer, billing_name="Klant", billing_email="k@example.com"
        )
        _brood(self.tenant, self.vat_laag, self.order)
        create_invoice_for_order(self.order, self.tenant)
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def test_service_weigert_retour_van_gefactureerde_verkoop(self) -> None:
        with self.assertRaisesMessage(ValueError, "creditfactuur"):
            process_retour(
                tenant=self.tenant, order_id=self.order.pk, reden="x", refund_methode="contant"
            )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_serializer_weigert_retour_van_gefactureerde_verkoop(self) -> None:
        s = RetourSerializer(
            data={"order_id": self.order.pk, "reden": "x", "refund_methode": "contant"},
            context={"request": self.request},
        )
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)


class RetourKopiebonTests(MadeFlowTestCase):
    """Een betaalde verkoop met een kopiebon (via de dagomzet) mag wel retour."""

    def setUp(self) -> None:
        from orders.services.invoice_service import create_invoice_for_order
        from payments.models import Payment

        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.factuurroute_aan = True
        self.tenant.save()
        self.order = _counter_order(
            self.tenant, self.customer, billing_name="Klant", billing_email="k@example.com"
        )
        _brood(self.tenant, self.vat_laag, self.order)
        Payment.objects.create(
            order=self.order, method="contant", amount=Decimal("10.00"), status="paid"
        )
        self.invoice = create_invoice_for_order(self.order, self.tenant)
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def test_kopiebon_mag_retour_met_creditdocument(self) -> None:
        self.assertTrue(self.invoice.via_dagomzet)

        process_retour(
            tenant=self.tenant, order_id=self.order.pk, reden="kapot", refund_methode="contant"
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "refunded")
        credit = self.invoice.credit_notes.get()
        self.assertTrue(credit.via_dagomzet)
        self.assertEqual(credit.total_incl_vat, -self.invoice.total_incl_vat)

    def test_serializer_laat_kopiebon_door(self) -> None:
        s = RetourSerializer(
            data={"order_id": self.order.pk, "reden": "x", "refund_methode": "contant"},
            context={"request": self.request},
        )
        self.assertTrue(s.is_valid(), s.errors)
