"""De taalwrite wacht op echte rijlocks en hercontroleert intrekking na het wachten."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from typing import Any
from unittest import skipUnless

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import connection, connections, transaction
from django.test import Client, RequestFactory, TransactionTestCase

from accounts.models import CustomerAccount
from accounts.services.session_security import KASSA_BINDING_KEY
from core.models import ActivityLog, Tenant
from core.services.language_preference import set_language_preference
from customers.models import Customer
from kassa.models import KassaTrustedDevice
from products.models import PriceCategory


@skipUnless(connection.vendor == "postgresql", "Echte PostgreSQL-rijlocks vereist")
class LanguagePreferenceLockTests(TransactionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(
            name="Taalproef", slug="taalproef", language_pack="nl_en_de_fr"
        )
        self.user = User.objects.create_user(username="taalproef")
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(tenant=self.tenant, name="Test Klant")
        self.account = CustomerAccount.objects.create(
            tenant=self.tenant, customer=self.customer, user=self.user
        )
        client = Client()
        client.force_login(self.user)
        self.request = RequestFactory().post("/taal/")
        self.request.user = self.user
        self.request.tenant = self.tenant  # type: ignore[attr-defined]
        self.request.urlconf = "shop.urls"  # type: ignore[attr-defined]
        self.request.session = client.session
        dict(self.request.session)  # Geen gedeelde luie session-load tussen threads.

    def assert_loses_to(
        self, target: CustomerAccount | Tenant | KassaTrustedDevice, field: str, value: object
    ) -> None:
        reached = Event()

        def observe(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
            if "UPDATE" in sql and "FOR " in sql and f'"{target._meta.db_table}"' in sql:
                reached.set()
            return execute(sql, params, many, context)

        def choose() -> bool:
            try:
                with connection.execute_wrapper(observe):
                    set_language_preference(request=self.request, language="fr")
                return True
            except (PermissionDenied, ValueError):
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            with transaction.atomic():
                type(target).objects.select_for_update().get(pk=target.pk)
                future = workers.submit(choose)
                self.assertTrue(reached.wait(timeout=5))
                if isinstance(target, Tenant):
                    # Zoals een kassatelling: tenantlock plus een nieuwe actor-FK.
                    ActivityLog.objects.create(tenant=self.tenant, actor=self.user, action="probe")
                    with connection.cursor() as cursor:
                        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                setattr(target, field, value)
                target.save(update_fields=[field])
            self.assertFalse(future.result(timeout=5))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.language_preference, "")
        self.assertFalse(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="language_preference_updated")
            .exists()
        )

    def test_account_revocation_commits_before_waiting_choice(self) -> None:
        self.assert_loses_to(self.account, "is_active", False)

    def test_release_revocation_commits_before_waiting_choice(self) -> None:
        self.assert_loses_to(self.tenant, "language_pack", "nl")

    def test_device_revocation_commits_before_waiting_choice(self) -> None:
        device = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="a" * 64
        )
        self.request.session[KASSA_BINDING_KEY] = {
            "device_id": device.pk,
            "tenant_id": self.tenant.pk,
        }
        self.assert_loses_to(device, "revoked_at", datetime(2026, 11, 5, tzinfo=UTC))
