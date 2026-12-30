"""Betaalwijze wisselen en de mail opnieuw sturen (COMMIT_16).

Twee endpoints op de bestaande herhalingen-API. De weigeringen zijn dezelfde als
bij het aanmaken, met dezelfde teksten.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate
from products.models import Product, ProductPrice
from recurring_orders.serializers_mandate import REASON_STAFF_ONLY
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate import REASON_GATE_OFF

_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
RUN_DAY = date(2026, 5, 8)


class MandateSwitchApiTests(FrozenTimeMixin, MadeFlowTestCase):
    """De bakker wisselt de betaalwijze van een lopende herhaling."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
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

    def _post(self, pad: str, payload: dict[str, Any] | None = None) -> Any:
        return self.client.post(
            f"/api/order-schedules/{self.schedule.pk}/{pad}/",
            data=json.dumps(payload or {}),
            content_type="application/json",
            HTTP_HOST=self.tenant.domain or "testserver",
        )

    def _profiel_klaar(self) -> None:
        patcher = patch(_CLIENT)
        mock_client = patcher.start()
        client = MagicMock()
        client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
        mock_client.return_value = client
        self.addCleanup(patcher.stop)

    def test_wisselen_naar_incasso_start_een_aanvraag(self) -> None:
        self._profiel_klaar()
        with patch("recurring_orders.services.mandate.enqueue"):
            response = self._post("template-payment-method", {"payment_method": "direct_debit"})

        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["mandate_requested"])
        self.schedule.refresh_from_db()
        assert self.schedule.template is not None
        self.schedule.template.refresh_from_db()
        self.assertEqual(self.schedule.template.payment_method, "direct_debit")
        self.assertEqual(
            DirectDebitMandate.objects.for_tenant(self.tenant).count(),
            1,
        )

    def test_herhaling_blijft_lopen_bij_het_wisselen(self) -> None:
        """De klant krijgt gewoon zijn brood; alleen de betaalwijze wisselt."""
        self._profiel_klaar()
        with patch("recurring_orders.services.mandate.enqueue"):
            self._post("template-payment-method", {"payment_method": "direct_debit"})

        self.schedule.refresh_from_db()
        self.assertTrue(self.schedule.is_active)

    def test_wisselen_weg_van_incasso_laat_het_mandaat_staan(self) -> None:
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        response = self._post("template-payment-method", {"payment_method": "on_account"})

        self.assertEqual(response.status_code, 200, response.content)
        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_VALID)
        assert self.schedule.template is not None
        self.schedule.template.refresh_from_db()
        self.assertEqual(self.schedule.template.payment_method, "on_account")

    def test_poort_dicht_geeft_400_met_dezelfde_reden(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        response = self._post("template-payment-method", {"payment_method": "direct_debit"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(REASON_GATE_OFF, json.dumps(response.json()))

    def test_klant_rol_mag_niet_wisselen_naar_incasso(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(is_active=False)
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.client.force_login(self.user)
        response = self._post("template-payment-method", {"payment_method": "direct_debit"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(REASON_STAFF_ONLY, json.dumps(response.json()))

    def test_onbekende_betaalwijze_geeft_400(self) -> None:
        response = self._post("template-payment-method", {"payment_method": "bitcoin"})
        self.assertEqual(response.status_code, 400)

    def test_klant_mag_geen_enkele_template_betaalwijze_wijzigen(self) -> None:
        from recurring_orders.models.template import PAYMENT_METHOD_CHOICES

        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(is_active=False)
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
        )
        self.client.force_login(self.user)
        assert self.schedule.template is not None
        before = self.schedule.template.payment_method
        for allowed in (False, True):
            account.allows_on_account = allowed
            account.save(update_fields=["allows_on_account"])
            for method, _label in PAYMENT_METHOD_CHOICES:
                with self.subTest(allowed=allowed, method=method):
                    response = self._post("template-payment-method", {"payment_method": method})
                    self.assertEqual(response.status_code, 400)
                    self.schedule.template.refresh_from_db()
                    self.assertEqual(self.schedule.template.payment_method, before)


class MandateResendInviteApiTests(MandateSwitchApiTests):
    """Mail opnieuw sturen: één per uur, en de vorige link vervalt."""

    def _mandate(self) -> DirectDebitMandate:
        return DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_PENDING,
            invite_sent_at=timezone.now() - timedelta(hours=2),
        )

    def test_opnieuw_sturen_maakt_de_oude_link_ongeldig(self) -> None:
        from recurring_orders.services.mandate_invite import (
            load_mandate_invite,
            make_mandate_invite_token,
        )

        mandate = self._mandate()
        oud_token = make_mandate_invite_token(mandate)

        with patch("recurring_orders.services.mandate.enqueue"):
            response = self._post("mandate-invite")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(load_mandate_invite(oud_token, self.tenant))

    def test_binnen_een_uur_geen_tweede_mail(self) -> None:
        mandate = self._mandate()
        mandate.invite_sent_at = timezone.now()
        mandate.save(update_fields=["invite_sent_at"])

        with patch("recurring_orders.services.mandate.enqueue") as mock_enqueue:
            response = self._post("mandate-invite")

        self.assertEqual(response.status_code, 400)
        mock_enqueue.assert_not_called()

    def test_zonder_wachtende_machtiging_geeft_400(self) -> None:
        response = self._post("mandate-invite")
        self.assertEqual(response.status_code, 400)
