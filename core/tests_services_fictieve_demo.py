"""Volledige lokale demo-opdracht: weigeren, preview, vulling en exacte herhaling."""

from __future__ import annotations

from datetime import date
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from django.apps import apps
from django.core.management import CommandError, call_command
from django.test import override_settings
from pypdf import PdfReader

from branding.models import BrandKit
from core.models import ActivityLog, Tenant, TenantStaff
from core.services.fictieve_demo import FictieveDemoError, seed_fictieve_demo
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.invoice_context import build_invoice_context
from orders.models import Invoice, Order
from orders.pdf.dispatcher import generate_invoice_pdf
from payments.models import TenantPaymentSettings
from products.models import Product


@override_settings(
    DEBUG=True,
    MOLLIE_API_KEY="",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class FictieveDemoTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = TemporaryDirectory(prefix="fictieve-opdracht-")
        self.addCleanup(directory.cleanup)
        self.media = Path(directory.name)
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.demo = Tenant.objects.create(name="Lege demo", slug="volledige-demo", is_demo=True)
        TenantStaff.objects.create(tenant=self.demo, user=self.user, role="owner")
        clock = self.enterContext(patch("orders.services.invoice_service.date", wraps=date))
        clock.today.return_value = self.FIXED_NOW.date()

    def _snapshot(self) -> tuple[dict[str, list[dict[str, Any]]], dict[str, bytes]]:
        rows = {
            model._meta.label: list(model._base_manager.order_by("pk").values())
            for model in apps.get_models()
            if model._meta.managed and not model._meta.proxy
        }
        files = {
            str(path.relative_to(self.media)): path.read_bytes()
            for path in self.media.rglob("*")
            if path.is_file()
        }
        return rows, files

    def test_seed_fictieve_demo_preview_full_run_and_repeat(self) -> None:
        before = self._snapshot()
        output = StringIO()
        call_command("seed_fictieve_demo", tenant_id=self.demo.pk, dry_run=True, stdout=output)
        self.assertIn("Proefmodus", output.getvalue())
        self.assertEqual(self._snapshot(), before)
        with (
            patch(
                "orders.services.invoice_email.create_invoice_payment_link",
                side_effect=AssertionError("provider"),
            ),
            patch("django.core.mail.message.EmailMessage.send", side_effect=AssertionError("mail")),
            self.captureOnCommitCallbacks(execute=True),
        ):
            call_command("seed_fictieve_demo", tenant_id=self.demo.pk, stdout=StringIO())
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.demo_dataset, "fictief-v1")
        self.assertEqual(Product.objects.filter(tenant=self.demo).count(), 3)
        self.assertEqual(Order.objects.filter(tenant=self.demo).count(), 3)
        self.assertTrue(Invoice.objects.get(tenant=self.demo).is_paid)
        self.assertEqual(
            ActivityLog.objects.filter(tenant=self.demo, action="demo_seeded").count(), 1
        )
        populated = self._snapshot()
        for dry_run in (False, True):
            seed_fictieve_demo(self.demo.pk, dry_run=dry_run)
            self.assertEqual(self._snapshot(), populated)
        self.assertEqual(
            Tenant.objects.filter(pk=self.other_tenant.pk).values().get(),
            before[0]["core.Tenant"][1],
        )

    def test_environment_guards_reject_before_writes(self) -> None:
        for settings in (
            {"DEBUG": False},
            {"MOLLIE_API_KEY": "configured"},
            {"EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend"},
            {"STORAGES": {"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}}},
        ):
            with self.subTest(settings=settings), override_settings(**settings):
                with self.assertRaises(FictieveDemoError):
                    seed_fictieve_demo(self.demo.pk)
        self.assertFalse(Product.objects.filter(tenant=self.demo).exists())
        self.assertEqual(list(self.media.rglob("*")), [])

    def test_seed_fictieve_demo_renders_a_paid_example_pdf(self) -> None:
        seed_fictieve_demo(self.demo.pk)
        invoice = Invoice.objects.get(tenant=self.demo)
        pdf = generate_invoice_pdf(build_invoice_context(invoice))
        reader = PdfReader(BytesIO(pdf))
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertEqual(len(reader.pages), 1)
        self.assertIn("MadeFlow", text)
        self.assertIn("DEMO", text)
        self.assertIn("betaald", text.casefold())
        self.assertIn("13,70", text)

    def test_tenant_guards_reject_both_preview_and_execution(self) -> None:
        for changes in (
            {"is_demo": False},
            {"is_active": False},
            {"demo_dataset": "onbekend"},
            {"mollie_api_key": "configured"},
            {"company_address": "Bestaande inhoud"},
            {"notification_email": "bestaand@example.invalid"},
            {"legal_terms_content": "Bestaande tekst"},
        ):
            original = {field: getattr(self.demo, field) for field in changes}
            Tenant.objects.filter(pk=self.demo.pk).update(**changes)
            before = self._snapshot()
            for dry_run in (False, True):
                with (
                    self.subTest(changes=changes, dry_run=dry_run),
                    self.assertRaises(CommandError),
                ):
                    call_command("seed_fictieve_demo", tenant_id=self.demo.pk, dry_run=dry_run)
                self.assertEqual(self._snapshot(), before)
            Tenant.objects.filter(pk=self.demo.pk).update(**original)

    def test_existing_related_content_refuses_without_touching_it(self) -> None:
        kit = BrandKit.objects.create(tenant=self.demo, about_text="Bestaand verhaal")
        before = self._snapshot()
        with self.assertRaisesMessage(FictieveDemoError, "branding.BrandKit"):
            seed_fictieve_demo(self.demo.pk)
        self.assertEqual(self._snapshot(), before)
        kit.delete()
        Product.objects.create(tenant=self.demo, name="Bestaand product")
        with self.assertRaisesMessage(FictieveDemoError, "products.Product"):
            seed_fictieve_demo(self.demo.pk, dry_run=True)

    def test_command_requires_explicit_target_and_has_no_force_or_clear(self) -> None:
        with self.assertRaises(CommandError):
            call_command("seed_fictieve_demo", dry_run=True)
        for option in ("--force", "--clear"):
            with self.subTest(option=option), self.assertRaises(CommandError):
                call_command("seed_fictieve_demo", "--tenant-id", str(self.demo.pk), option)
        for tenant_id in (0, -1, True, 999999):
            with self.subTest(tenant_id=tenant_id), self.assertRaises(FictieveDemoError):
                seed_fictieve_demo(tenant_id)

    def test_automatic_payment_settings_must_still_be_unconfigured(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.demo).update(
            mollie_oauth_status="connected"
        )
        with self.assertRaisesMessage(FictieveDemoError, "mollie_oauth_status"):
            seed_fictieve_demo(self.demo.pk)
        self.assertFalse(Product.objects.filter(tenant=self.demo).exists())

    def test_failed_full_run_rolls_back_marker_and_database(self) -> None:
        before = self._snapshot()[0]
        with patch("core.services.fictieve_demo._seed_business", side_effect=ValueError("factuur")):
            with self.assertRaisesMessage(ValueError, "factuur"):
                seed_fictieve_demo(self.demo.pk)
        self.assertEqual(self._snapshot()[0], before)
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.demo_dataset, "")
