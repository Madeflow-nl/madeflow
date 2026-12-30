"""Echte rijlocks: login, intrekken en TOTP-reset met concurrerende verbindingen."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from typing import Any
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection, connections, transaction
from django.test import Client, RequestFactory, TransactionTestCase
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.session_security import (
    revoke_user_sessions,
    session_is_current,
    stamp_authenticated_session,
)
from accounts.services.totp import reset_totp, verify_login_code
from accounts.services.totp_recovery import consume_code, generate_codes
from core.models import Tenant, TenantStaff


@skipUnless(connection.vendor == "postgresql", "Echte PostgreSQL-rijlocks vereist")
class SessionSecurityLockTests(TransactionTestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(username="fictieve-lockuser", password="testpass")
        self.tenant = Tenant.objects.create(name="Lockproef", slug="lockproef")
        self.staff = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        client = Client()
        client.force_login(self.user)
        self.request = RequestFactory().get("/")
        self.request.user = self.user
        self.request.session = client.session
        self.request.session.load()

    def observe_user_lock(self, reached: Event) -> Any:
        def observe(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
            if "FOR UPDATE" in sql and '"auth_user"' in sql:
                reached.set()
            return execute(sql, params, many, context)

        return observe

    def test_intrekking_committeert_voor_wachtende_login(self) -> None:
        reached = Event()

        def login() -> bool:
            try:
                with connection.execute_wrapper(self.observe_user_lock(reached)):
                    stamp_authenticated_session(self.request, self.user)
                return self.request.user.is_authenticated
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            with transaction.atomic():
                User.objects.select_for_update().get(pk=self.user.pk)
                future = workers.submit(login)
                self.assertTrue(reached.wait(timeout=5))
                self.user.is_active = False
                self.user.save(update_fields=["is_active"])
            self.assertFalse(future.result(timeout=5))
        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        self.assertFalse(session_is_current(self.request, self.user))

    def test_login_committeert_voor_wachtende_intrekking_en_late_save(self) -> None:
        reached = Event()

        def revoke() -> None:
            try:
                with connection.execute_wrapper(self.observe_user_lock(reached)):
                    revoke_user_sessions(self.user)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            with transaction.atomic():
                stamp_authenticated_session(self.request, self.user)
                future = workers.submit(revoke)
                self.assertTrue(reached.wait(timeout=5))
                self.assertTrue(session_is_current(self.request, self.user))
            future.result(timeout=5)
        self.request.session["voorkeur"] = "late save"
        self.request.session.save()
        self.assertFalse(session_is_current(self.request, self.user))

    def test_staff_save_vergrendelt_geen_gejoinde_user(self) -> None:
        def change_role() -> None:
            try:
                staff = TenantStaff.objects.get(pk=self.staff.pk)
                staff.role = TenantStaff.ROLE_CASHIER
                staff.save(update_fields=["role"])
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            with transaction.atomic():
                User.objects.select_for_update().get(pk=self.user.pk)
                workers.submit(change_role).result(timeout=5)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.role, TenantStaff.ROLE_CASHIER)

    def test_totp_verify_save_kan_device_na_reset_niet_herinvoegen(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, confirmed=True)
        code = str(
            totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)
        ).zfill(device.digits)
        verifying, release, resetting = Event(), Event(), Event()
        original_verify = TOTPDevice.verify_token

        def observed_verify(instance: TOTPDevice, token: str) -> bool:
            verifying.set()
            if not release.wait(timeout=5):
                raise AssertionError("Geen vrijgave van verificatie")
            return bool(original_verify(instance, token))

        def verify() -> bool:
            try:
                return verify_login_code(self.user, code) is not None
            finally:
                connections.close_all()

        def reset() -> None:
            try:
                with connection.execute_wrapper(self.observe_user_lock(resetting)):
                    reset_totp(staff=self.staff, tenant=self.tenant, actor=self.user)
            finally:
                connections.close_all()

        with (
            patch.object(TOTPDevice, "verify_token", observed_verify),
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            try:
                verification = workers.submit(verify)
                self.assertTrue(verifying.wait(timeout=5))
                resetting_future = workers.submit(reset)
                self.assertTrue(resetting.wait(timeout=5))
            finally:
                release.set()
            self.assertTrue(verification.result(timeout=5))
            resetting_future.result(timeout=5)
        self.assertFalse(TOTPDevice.objects.filter(user=self.user).exists())
        self.assertFalse(session_is_current(self.request, self.user))

    def test_een_herstelcode_heeft_precies_een_gelijktijdige_winnaar(self) -> None:
        code = generate_codes(self.user)[0]
        start = Barrier(2)

        def recover() -> bool:
            try:
                start.wait(timeout=5)
                return consume_code(self.user, code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(recover) for _ in range(2)]
            self.assertEqual(sum(future.result(timeout=5) for future in futures), 1)
        self.assertFalse(session_is_current(self.request, self.user))
