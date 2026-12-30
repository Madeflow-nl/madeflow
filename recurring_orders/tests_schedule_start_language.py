"""Taal bij interne en klantgestarte vaste bestelling (COMMIT_56)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate import request_mandate

ENDPOINT = "/api/order-schedules/"
_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


@override_settings(ALLOWED_HOSTS=["*"])
class ScheduleStartLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.template = self.order(self.customer)

    def order(self, customer: Customer) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
            language="de",
        )

    def payload(self) -> str:
        return json.dumps(
            {
                "customer": self.customer.id,
                "template_order": self.template.id,
                "frequency": "weekly",
                "weekday_mask": [],
                "interval_days": None,
                "start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
            }
        )

    def start(self, **changes: object) -> OrderSchedule:
        values: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "template_order": self.template,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": timezone.localdate() + timedelta(days=1),
            "created_by_tenant": True,
        }
        values.update(changes)
        return create_schedule(**values)  # type: ignore[arg-type]

    def test_customer_start_takes_the_screen_language(self) -> None:
        user = User.objects.create_user(username="klant-fr", password="klantpass-1")  # noqa: S106
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        # Een ingelogde klant ziet zijn profieltaal (COMMIT_21); die is hier Frans.
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])
        client = Client()
        client.login(username="klant-fr", password="klantpass-1")  # noqa: S106
        response = client.post(
            ENDPOINT,
            data=self.payload(),
            content_type="application/json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(OrderSchedule.objects.get(pk=response.json()["id"]).language, "fr")

    def test_staff_start_uses_customer_preference_never_staff_language(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(language_preference="de")
        self.customer.language_preference = "en"
        self.customer.save(update_fields=["language_preference"])
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "de"
        response = self.client.post(ENDPOINT, data=self.payload(), content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(OrderSchedule.objects.get(pk=response.json()["id"]).language, "en")

    def test_without_preference_tenant_default_and_source_order_is_no_source(self) -> None:
        # De bronbestelling is Duits; zonder voorkeur geldt toch de tenantstandaard.
        self.assertEqual(self.start().language, "nl")

    def test_unreleased_choice_creates_nothing_and_nl_only_tenant_stays_dutch(self) -> None:
        for taal in ("es", "xx"):
            with self.subTest(taal=taal), self.assertRaises(ValueError):
                self.start(language=taal)
        self.assertFalse(OrderSchedule.objects.exists())
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        with self.assertRaises(ValueError):
            self.start(language="fr")
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])
        self.assertEqual(self.start().language, "nl")

    def test_mandate_start_carries_the_customer_choice(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        methods = []
        for code in ("ideal", "directdebit"):
            method = MagicMock()
            method.id = code
            methods.append(method)
        with patch(_CLIENT) as mollie:
            mollie.return_value.methods.list.return_value = methods
            schedule, _ = request_mandate(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=timezone.localdate() + timedelta(days=1),
                actor=self.user,
                created_by_tenant=False,
                language="en",
            )
        schedule.refresh_from_db()
        self.assertEqual((schedule.language, schedule.is_active), ("en", False))
