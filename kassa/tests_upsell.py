"""Tests voor kassa-upsell: extra artikelen op een afhaal-order (COMMIT_2b).

Dekt de service (``kassa.services.upsell``): fail-closed guards (ADR-0002
regel 2), idempotentie via het audit-anker, alles-of-niets-transactie, de
dagomzet-reparatie (echte integratie + delta-contract) en de view-laag
(rol-gate, tenant-isolatie, foutmapping). De serializer-laag heeft dedicated
tests in ``kassa/tests_serializers.py``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, TenantStaff
from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.services.checkout import DEFAULT_KASSA_FREE_AMOUNT_CAP
from kassa.services.upsell import UpsellError, add_upsell_lines
from orders.models import DailyRevenue, FreeLinePreset, Invoice, Order, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.order_edit import OrderEditService
from payments.models import Payment
from products.models import PriceCategory, Product, ProductOption, ProductPrice

TARGET_DATE = date(2026, 3, 16)


class _UpsellTestBase(MadeFlowTestCase):
    """Brood 3.50 + croissant 1.50 (retail, 9%); afhaal-order met croissant-regel."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.brood = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("3.50")
        )
        self.croissant = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.croissant, category=self.price_category, price=Decimal("1.50")
        )

    def _pickup_order(self, *, with_line: bool = True, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "ready_pickup",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "total": Decimal("0.00"),
        }
        defaults.update(kwargs)
        # Geblokkeerde statussen pas NA het toevoegen van de fixture-regel
        # zetten (add_order_line weigert ze terecht). Om dezelfde reden gaat de
        # split-parent-vlag er pas achteraf op: de edit-service weigert een
        # gesplitste moeder, en dat is precies wat de test hieronder aantoont.
        final_status = defaults.pop("status")
        final_split_parent = defaults.pop("is_split_parent", False)
        defaults["status"] = "ready_pickup"
        order = Order.objects.create(**defaults)
        if with_line:
            # Bestaande regel via dezelfde engine zodat de totalen kloppen:
            # croissant 2x -> totaal 3.28 incl (B2C).
            OrderEditService().add_order_line(order, self.croissant.pk, 2)
            order.refresh_from_db()
        if final_status != order.status:
            order.status = final_status
            order.save(update_fields=["status"])
        if final_split_parent:
            order.is_split_parent = True
            order.save(update_fields=["is_split_parent"])
        return order

    def _upsell(
        self, order: Order, lines: list[dict[str, Any]] | None = None, **kw: Any
    ) -> dict[str, Any]:
        return add_upsell_lines(
            tenant=self.tenant,
            order_id=order.pk,
            lines=lines if lines is not None else [{"product_id": self.brood.pk, "quantity": 2}],
            idempotency_key=kw.pop("key", uuid4()),
            **kw,
        )


class UpsellServiceTests(_UpsellTestBase):
    """Happy path, idempotentie, saldo, prijzen, merge en opties."""

    def test_happy_adds_lines_and_returns_totals(self) -> None:
        """2 broden op een croissant-order: totalen, audit en respons kloppen."""
        order = self._pickup_order()
        result = self._upsell(order)

        self.assertTrue(result["created"])
        self.assertEqual(result["order_id"], order.pk)
        # croissant 3.28 + brood 2x3.82 = 10.92 incl (B2C, 9%)
        self.assertEqual(result["new_total"], "10.92")
        self.assertEqual(result["openstaand_saldo"], "10.92")  # cod: niets betaald
        self.assertEqual(order.lines.count(), 2)
        # De respons levert de regels (met id) zodat de kassa-kaart het toegevoegde
        # artikel meteen toont + bewerkbaar maakt (COMMIT_5-interactie).
        self.assertEqual(len(result["lines"]), 2)
        self.assertTrue(all("id" in ln for ln in result["lines"]))
        audit = AuditLog.objects.for_tenant(self.tenant).filter(action="kassa_upsell")
        self.assertEqual(audit.count(), 1)
        self.assertIn("idempotency_key", audit.get().field_changes)

    def test_idempotent_retry_same_key(self) -> None:
        """Zelfde idempotency_key twee keer: geen dubbele regels, zelfde respons."""
        order = self._pickup_order()
        key = uuid4()
        first = self._upsell(order, key=key)
        second = self._upsell(order, key=key)

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["new_total"], second["new_total"])
        self.assertEqual(order.lines.count(), 2)
        self.assertEqual(order.lines.get(product=self.brood).quantity, 2)
        self.assertEqual(
            AuditLog.objects.for_tenant(self.tenant).filter(action="kassa_upsell").count(), 1
        )

    def test_openstaand_saldo_with_mollie_prepayment(self) -> None:
        """Mollie-vooruitbetaald: saldo = nieuw totaal minus betaald."""
        order = self._pickup_order(payment_method="mollie")
        Payment.objects.create(
            order=order,
            method="mollie",
            amount=Decimal("3.28"),
            status="paid",
            paid_at=timezone.now(),
        )
        result = self._upsell(order)
        self.assertEqual(result["new_total"], "10.92")
        self.assertEqual(result["openstaand_saldo"], "7.64")  # 10.92 - 3.28

    def test_b2b_price_category(self) -> None:
        """Klant met afwijkende prijscategorie krijgt die prijs, niet retail."""
        horeca = PriceCategory.objects.create(
            tenant=self.tenant, name="Horeca", slug="horeca", display_incl_vat=False
        )
        ProductPrice.objects.create(product=self.brood, category=horeca, price=Decimal("3.00"))
        self.customer.price_category = horeca
        self.customer.save(update_fields=["price_category"])

        order = self._pickup_order(with_line=False)
        self._upsell(order, lines=[{"product_id": self.brood.pk, "quantity": 1}])
        line = order.lines.get()
        self.assertEqual(line.unit_price, Decimal("3.00"))

    def test_merge_with_existing_line(self) -> None:
        """Zelfde product als bestaande regel: aantallen samengevoegd, geen extra regel."""
        order = self._pickup_order()  # croissant 2x bestaat al
        self._upsell(order, lines=[{"product_id": self.croissant.pk, "quantity": 2}])
        self.assertEqual(order.lines.count(), 1)
        self.assertEqual(order.lines.get().quantity, 4)

    def test_option_line_via_upsell(self) -> None:
        """Opties werken bij upsell (bewuste keuze): toeslag + snapshot op de regel."""
        gesneden = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        order = self._pickup_order(with_line=False)
        self._upsell(
            order,
            lines=[
                {
                    "product_id": self.brood.pk,
                    "quantity": 1,
                    "selected_option_ids": [gesneden.pk],
                }
            ],
        )
        line = order.lines.get()
        self.assertEqual(line.unit_price, Decimal("4.00"))  # 3.50 + 0.50
        self.assertEqual(line.selected_options[0]["name"], "Gesneden")


class UpsellGuardTests(_UpsellTestBase):
    """Fail-closed service-guards (ADR-0002 regel 2), ook zonder serializer."""

    def test_refused_statuses(self) -> None:
        for status in ("completed", "cancelled", "refunded", "delivered"):
            with self.subTest(status=status):
                order = self._pickup_order(status=status)
                with self.assertRaises(UpsellError):
                    self._upsell(order)
                self.assertEqual(order.lines.count(), 1)  # alleen de fixture-regel

    def test_refused_invoiced_order(self) -> None:
        order = self._pickup_order()
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-TEST-1",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate() + timedelta(days=14),
            total_excl_vat=Decimal("3.01"),
            total_vat=Decimal("0.27"),
            total_incl_vat=Decimal("3.28"),
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])
        with self.assertRaises(UpsellError):
            self._upsell(order)
        self.assertEqual(order.lines.count(), 1)

    def test_refused_counter_order_direct_service_call(self) -> None:
        """Misbruikscenario: directe service-call met een counter-order."""
        order = self._pickup_order(fulfilment_type="counter", with_line=False)
        with self.assertRaises(UpsellError):
            self._upsell(order)
        self.assertEqual(order.lines.count(), 0)

    def test_refused_split_parent(self) -> None:
        order = self._pickup_order(is_split_parent=True)
        with self.assertRaises(UpsellError):
            self._upsell(order)

    def test_refused_empty_lines(self) -> None:
        order = self._pickup_order()
        with self.assertRaises(UpsellError):
            self._upsell(order, lines=[])

    def test_capacity_failure_is_all_or_nothing(self) -> None:
        """Tweede regel faalt op capaciteit: ook de eerste regel wordt teruggedraaid.

        Order voor MORGEN: daar bindt de cap nog (de productie moet nog komen).
        Een order voor vandaag valt onder de carve-out en kent geen cap meer,
        zie ``test_today_order_ignores_capacity``.
        """
        taart = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            sku="TA001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=1,
        )
        ProductPrice.objects.create(
            product=taart, category=self.price_category, price=Decimal("12.00")
        )
        order = self._pickup_order(pickup_date=timezone.localdate() + timedelta(days=1))
        with self.assertRaises(ValueError):
            self._upsell(
                order,
                lines=[
                    {"product_id": self.brood.pk, "quantity": 1},
                    {"product_id": taart.pk, "quantity": 2},
                ],
            )
        self.assertEqual(order.lines.count(), 1)  # alleen de fixture-croissant
        self.assertFalse(
            AuditLog.objects.for_tenant(self.tenant).filter(action="kassa_upsell").exists()
        )

    def test_today_order_ignores_capacity(self) -> None:
        """Balie-verkoop: dagcap vol, maar op een vandaag-order mag het er nog bij.

        De cap plant productie; die is voor vandaag al geweest. Een los stuk over
        de toonbank verlaagt de bakcapaciteit niet.
        """
        taart = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            sku="TA002",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=1,
        )
        ProductPrice.objects.create(
            product=taart, category=self.price_category, price=Decimal("12.00")
        )
        order = self._pickup_order()  # pickup_date = vandaag

        result = self._upsell(order, lines=[{"product_id": taart.pk, "quantity": 5}])

        self.assertTrue(result["created"])
        self.assertEqual(order.lines.filter(product=taart).first().quantity, 5)  # type: ignore[union-attr]


class UpsellTenantIsolationTests(TwoTenantTestCase):
    """Order van een andere tenant: geweigerd, niets gewijzigd."""

    def test_other_tenant_order_refused(self) -> None:
        location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Winkel B", type="shop", is_active=True
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=location,
            fulfilment_type="pickup",
            payment_method="cod",
            total=Decimal("5.00"),
        )
        with self.assertRaises(UpsellError):
            add_upsell_lines(
                tenant=self.tenant,
                order_id=other_order.pk,
                lines=[{"product_id": product.pk, "quantity": 1}],
                idempotency_key=uuid4(),
            )
        self.assertEqual(other_order.lines.count(), 0)


class UpsellDailyRevenueTests(_UpsellTestBase):
    """Integratie met de COMMIT_1-reparatie: correctie bij gesyncte dagomzet."""

    def _synced_order(self) -> Order:
        # Mollie: boekt op besteldag terwijl de order nog ready_pickup is. Een
        # cod/contant/pin-order boekt pas bij 'completed' (geld-binnen-dag) en
        # 'completed' blokkeert upsell - dus alleen Mollie raakt dit scenario.
        order = self._pickup_order(
            payment_method="mollie",
            order_date=timezone.make_aware(datetime.combine(TARGET_DATE, datetime.min.time())),
            pickup_date=TARGET_DATE,
        )
        generate_daily_revenue(self.tenant, TARGET_DATE)
        order.refresh_from_db()
        dr = order.daily_revenue
        assert dr is not None
        dr.mark_synced("ext-123")
        return order

    def test_upsell_on_synced_day_creates_positive_correction(self) -> None:
        """Echte keten: upsell op een gesyncte dag boekt een positieve correctie."""
        order = self._synced_order()
        self._upsell(order)

        correction = DailyRevenue.objects.get(tenant=self.tenant, is_correction=True)
        self.assertEqual(correction.correction_order, order)
        # 2x brood = 7.64 incl / 7.01 excl (B2C, 9%)
        self.assertEqual(correction.total_excl_vat, Decimal("7.01"))
        self.assertGreater(correction.total_incl_vat, Decimal("0.00"))
        order.refresh_from_db()
        self.assertIsNotNone(order.daily_revenue)  # blijft gekoppeld

    def test_hook_receives_unsaved_delta_for_merge(self) -> None:
        """Delta-contract (tripwire COMMIT_1): merge geeft een ONBEWAARDE kopie
        met alleen het verschil, incl. unit_price_incl."""
        order = self._pickup_order()  # croissant 2x
        with patch("kassa.services.upsell.handle_order_lines_added_for_daily_revenue") as hook:
            self._upsell(order, lines=[{"product_id": self.croissant.pk, "quantity": 2}])

        hook.assert_called_once()
        hooked_order, added = hook.call_args.args
        self.assertEqual(hooked_order.pk, order.pk)
        self.assertEqual(len(added), 1)
        delta = added[0]
        self.assertIsNone(delta.pk)  # onbewaard
        self.assertEqual(delta.quantity, 2)
        self.assertEqual(delta.total_price, Decimal("3.01"))  # 6.02 - 3.01
        self.assertEqual(delta.unit_price_incl, Decimal("1.64"))  # meegekopieerd

    def test_hook_receives_saved_line_for_new_product(self) -> None:
        """Nieuwe regel: de opgeslagen regel zelf is de delta."""
        order = self._pickup_order()
        with patch("kassa.services.upsell.handle_order_lines_added_for_daily_revenue") as hook:
            self._upsell(order)  # brood = nieuw product op de order

        (_, added) = hook.call_args.args
        self.assertEqual(len(added), 1)
        self.assertIsNotNone(added[0].pk)
        self.assertEqual(added[0].product, self.brood)


@override_settings(ALLOWED_HOSTS=["*"])
class UpsellViewTests(_UpsellTestBase):
    """View-laag: rol-gate, serializer-weigeringen en happy flow via HTTP.

    ``ALLOWED_HOSTS=["*"]`` omdat de kassa-POST naar ``kassa.testbakkerij.nl``
    gaat; zonder deze override wijst Django de host af met 400 (DisallowedHost)
    vóór de view. Zie docs/CONTRIBUTING (API-tests met HTTP_HOST).
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")

    def _post(self, client: Client, payload: dict[str, Any]) -> Any:
        return client.post(
            "/api/pickup/upsell/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def _payload(self, order: Order, **kw: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "order_id": order.pk,
            "idempotency_key": str(uuid4()),
            "lines": [{"product_id": self.brood.pk, "quantity": 2}],
        }
        payload.update(kw)
        return payload

    def test_cashier_upsell_happy(self) -> None:
        order = self._pickup_order()
        resp = self._post(self.cashier_client, self._payload(order))
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["new_total"], "10.92")
        self.assertEqual(body["openstaand_saldo"], "10.92")
        self.assertTrue(body["created"])
        self.assertEqual(order.lines.count(), 2)

    def test_idempotent_retry_via_view(self) -> None:
        order = self._pickup_order()
        payload = self._payload(order)
        first = self._post(self.cashier_client, payload)
        second = self._post(self.cashier_client, payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.json()["created"])
        self.assertEqual(order.lines.count(), 2)

    def test_non_cashier_forbidden(self) -> None:
        order = self._pickup_order()
        User.objects.create_user(username="norole", password="pw")  # noqa: S106
        client = Client()
        client.login(username="norole", password="pw")
        resp = self._post(client, self._payload(order))
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(order.lines.count(), 1)

    def test_completed_order_rejected_by_serializer(self) -> None:
        order = self._pickup_order(status="completed")
        resp = self._post(self.cashier_client, self._payload(order))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(order.lines.count(), 1)

    def test_unknown_order_rejected(self) -> None:
        order = self._pickup_order()
        resp = self._post(self.cashier_client, self._payload(order, order_id=999999))
        self.assertEqual(resp.status_code, 400)

    def test_too_many_lines_rejected(self) -> None:
        order = self._pickup_order()
        lines = [{"product_id": self.brood.pk, "quantity": 1}] * 21
        resp = self._post(self.cashier_client, self._payload(order, lines=lines))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(order.lines.count(), 1)


class FreeLineUpsellTests(_UpsellTestBase):
    """Een vrije regel (los bedrag) toevoegen aan een afhaal-order via de upsell-flow."""

    def setUp(self) -> None:
        super().setUp()
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )

    def _free(self, amount: str = "2.50") -> list[dict[str, Any]]:
        return [
            {
                "free_amount": Decimal(amount),
                "preset_id": self.preset.pk,
                "description": "Statiegeld",
            }
        ]

    def test_vrije_regel_toegevoegd_aan_afhaalorder(self) -> None:
        order = self._pickup_order()
        before_total = order.total_incl_vat
        self._upsell(order, self._free(), actor=self.user)
        line = order.lines.get(product__isnull=True)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(line.tax_rate, Decimal("0.09"))
        self.assertEqual(line.line_total_incl_vat, Decimal("2.50"))
        order.refresh_from_db()
        self.assertEqual(order.total_incl_vat, before_total + Decimal("2.50"))

    def test_audit_logt_vrije_regel_zonder_product_id_crash(self) -> None:
        order = self._pickup_order()
        self._upsell(order, self._free(), actor=self.user)
        self.assertTrue(
            AuditLog.objects.for_tenant(self.tenant).filter(action="kassa_upsell").exists()
        )
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="free_line_sold").exists()
        )

    def test_boven_plafond_geweigerd_geen_regel(self) -> None:
        order = self._pickup_order()
        before = order.lines.count()
        over = str(DEFAULT_KASSA_FREE_AMOUNT_CAP + Decimal("1.00"))
        with self.assertRaises(ValueError):
            self._upsell(order, self._free(over), actor=self.user)
        order.refresh_from_db()
        self.assertEqual(order.lines.count(), before)

    def test_onbekende_preset_geweigerd_geen_regel(self) -> None:
        order = self._pickup_order()
        before = order.lines.count()
        with self.assertRaises(ValueError):
            self._upsell(
                order, [{"free_amount": Decimal("2.50"), "preset_id": 999999}], actor=self.user
            )
        order.refresh_from_db()
        self.assertEqual(order.lines.count(), before)

    def test_product_en_vrij_in_een_upsell(self) -> None:
        order = self._pickup_order()
        self._upsell(
            order,
            [{"product_id": self.brood.pk, "quantity": 1}] + self._free(),
            actor=self.user,
        )
        self.assertTrue(order.lines.filter(product=self.brood).exists())
        self.assertTrue(
            order.lines.filter(product__isnull=True, line_description="Statiegeld").exists()
        )
