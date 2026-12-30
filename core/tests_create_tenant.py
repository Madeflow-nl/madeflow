"""Tests for the create_tenant management command."""

from __future__ import annotations

from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from branding.models import BrandKit
from core.models import MaintenanceState, Tenant
from orders.models import PickupLocation
from products.models import PriceCategory, VatCategory
from site_settings.models import BakerySettings


class CreateTenantTest(TestCase):
    """Tests for the create_tenant command."""

    def _call(self, **kwargs: str) -> str:
        out = StringIO()
        defaults = {
            "name": "Bakkerij Pansen",
            "domain": "bakkerijpansen.nl",
            "admin_email": "info@pansen.example",
            "admin_password": "Pansen-Deeg-2026!",
        }
        defaults.update(kwargs)
        call_command("create_tenant", stdout=out, **defaults)
        return out.getvalue()

    def test_creates_complete_tenant(self) -> None:
        """Command creates tenant with all related records."""
        output = self._call()

        tenant = Tenant.objects.get(slug="bakkerij-pansen")
        self.assertEqual(tenant.name, "Bakkerij Pansen")
        self.assertEqual(tenant.domain, "bakkerijpansen.nl")
        self.assertEqual(tenant.hosting_mode, Tenant.HOSTING_FULL)

        # Admin user
        user = User.objects.get(username="info@pansen.example")
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.check_password("Pansen-Deeg-2026!"))

        # VatCategory 9% + 21%
        self.assertTrue(VatCategory.objects.filter(tenant=tenant, slug="laag").exists())
        self.assertTrue(VatCategory.objects.filter(tenant=tenant, slug="hoog").exists())

        # BrandKit with K5 defaults
        brandkit = BrandKit.objects.get(tenant=tenant)
        self.assertEqual(brandkit.color_accent, "#c9a961")

        # BakerySettings
        settings = BakerySettings.objects.get(tenant=tenant)
        self.assertEqual(settings.bakery_name, "Bakkerij Pansen")

        # PriceCategory
        self.assertTrue(PriceCategory.objects.filter(tenant=tenant, slug="retail").exists())
        # De webshop zoekt de standaard-klantgroep: zonder die markering gelden de
        # betaalwijzen uit de instellingen niet voor een gast (proefinstallatie 16 nov 2026).
        self.assertTrue(PriceCategory.objects.get(tenant=tenant, slug="retail").is_default)

        # PickupLocation
        self.assertTrue(PickupLocation.objects.filter(tenant=tenant, is_active=True).exists())

        # MaintenanceState
        self.assertTrue(MaintenanceState.objects.filter(tenant=tenant).exists())

        # Output shows staging URLs (domain_verified=False for new tenants)
        self.assertIn("bakkerijpansen.nl", output)
        self.assertIn("bakkerij-pansen-backoffice.madeflow.nl", output)

    def test_idempotent_no_crash(self) -> None:
        """Second run with same name gives warnings, no crash, no duplicates."""
        self._call()
        output = self._call()

        self.assertIn("Bestaat al", output)
        self.assertEqual(Tenant.objects.filter(slug="bakkerij-pansen").count(), 1)
        self.assertEqual(User.objects.filter(username="info@pansen.example").count(), 1)

    def test_admin_can_authenticate(self) -> None:
        """Created admin user can authenticate."""
        self._call()
        user = User.objects.get(username="info@pansen.example")
        self.assertTrue(user.check_password("Pansen-Deeg-2026!"))

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_shop_tenant_loadable(self) -> None:
        """Webshop homepage loads for the created tenant."""
        self._call()
        self.assertEqual(self.client.get("/", HTTP_HOST="bakkerijpansen.nl").status_code, 404)
        response = self.client.get("/", HTTP_HOST="bakkerij-pansen.madeflow.nl")
        self.assertEqual(response.status_code, 200)

    def test_mollie_key_stored(self) -> None:
        """Mollie key is saved on the tenant when provided."""
        self._call(mollie_key="test_abc123xyz")
        tenant = Tenant.objects.get(slug="bakkerij-pansen")
        self.assertEqual(tenant.mollie_api_key, "test_abc123xyz")

    def test_mollie_key_omitted(self) -> None:
        """Mollie key is empty when not provided."""
        self._call()
        tenant = Tenant.objects.get(slug="bakkerij-pansen")
        self.assertEqual(tenant.mollie_api_key, "")


class CreateTenantFactuurprefixTest(TestCase):
    """Een nieuwe bakkerij krijgt een eigen factuurprefix, niet de modelstandaard MF."""

    def test_prefix_uit_de_naam_met_f(self) -> None:
        call_command(
            "create_tenant",
            stdout=StringIO(),
            name="Bakkerij De Proef",
            admin_email="proef@example.com",
            admin_password="Wachtwoord-voor-test-1",
        )
        tenant = Tenant.objects.get(slug="bakkerij-de-proef")
        self.assertEqual(tenant.invoice_prefix, "BAKF")
        self.assertEqual(tenant.order_prefix, "BAK")

    def test_prefix_zonder_leestekens(self) -> None:
        from core.management.commands.create_tenant import _factuurprefix

        self.assertEqual(_factuurprefix("de-proef"), "DEPF")
        self.assertEqual(_factuurprefix("---"), "BAKF")
        tenant = Tenant(invoice_prefix=_factuurprefix("a-b"))
        tenant.clean_fields(
            exclude=[f.name for f in Tenant._meta.fields if f.name != "invoice_prefix"]
        )


class CreateTenantWachtwoordTest(TestCase):
    """Een zwak beheerderswachtwoord stopt het commando vóór er iets is aangemaakt."""

    def test_zwak_wachtwoord_geweigerd_zonder_tenant(self) -> None:
        from django.core.management.base import CommandError

        with self.assertRaisesMessage(CommandError, "Wachtwoord te zwak"):
            call_command(
                "create_tenant",
                stdout=StringIO(),
                name="Bakkerij Zwak",
                admin_email="zwak@example.com",
                admin_password="123",
            )
        self.assertFalse(Tenant.objects.filter(slug="bakkerij-zwak").exists())
        self.assertFalse(User.objects.filter(username="zwak@example.com").exists())


class CreateTenantEenBakkerijTest(TestCase):
    """Zonder MEERDERE_BAKKERIJEN draait een installatie één bakkerij."""

    def _maak(self, naam: str, email: str) -> None:
        call_command(
            "create_tenant",
            stdout=StringIO(),
            name=naam,
            admin_email=email,
            admin_password="Wachtwoord-voor-test-1",
        )

    @override_settings(MEERDERE_BAKKERIJEN=False)
    def test_eerste_bakkerij_mag_naast_de_lege_standaardtenant(self) -> None:
        self.assertTrue(Tenant.objects.filter(slug="default").exists())
        self._maak("Bakkerij Een", "een@example.com")
        self.assertTrue(Tenant.objects.filter(slug="bakkerij-een").exists())

    @override_settings(MEERDERE_BAKKERIJEN=False)
    def test_tweede_bakkerij_geweigerd_zonder_iets_aan_te_maken(self) -> None:
        from django.core.management.base import CommandError

        self._maak("Bakkerij Een", "een@example.com")
        with self.assertRaisesMessage(CommandError, "heeft al een bakkerij: 'Bakkerij Een'"):
            self._maak("Bakkerij Twee", "twee@example.com")
        self.assertFalse(Tenant.objects.filter(slug="bakkerij-twee").exists())
        self.assertFalse(User.objects.filter(username="twee@example.com").exists())

    @override_settings(MEERDERE_BAKKERIJEN=False)
    def test_dezelfde_bakkerij_opnieuw_blijft_idempotent(self) -> None:
        self._maak("Bakkerij Een", "een@example.com")
        self._maak("Bakkerij Een", "een@example.com")
        self.assertEqual(Tenant.objects.filter(slug="bakkerij-een").count(), 1)

    @override_settings(MEERDERE_BAKKERIJEN=False)
    def test_uitgezette_bakkerij_telt_ook(self) -> None:
        from django.core.management.base import CommandError

        self._maak("Bakkerij Een", "een@example.com")
        Tenant.objects.filter(slug="bakkerij-een").update(is_active=False)
        with self.assertRaises(CommandError):
            self._maak("Bakkerij Twee", "twee@example.com")

    @override_settings(MEERDERE_BAKKERIJEN=True)
    def test_met_de_instelling_aan_mag_een_tweede(self) -> None:
        self._maak("Bakkerij Een", "een@example.com")
        self._maak("Bakkerij Twee", "twee@example.com")
        self.assertTrue(Tenant.objects.filter(slug="bakkerij-twee").exists())

    @override_settings(MEERDERE_BAKKERIJEN=False)
    def test_standaardtenant_in_gebruik_telt_als_bakkerij(self) -> None:
        from django.core.management.base import CommandError

        from products.models import Product

        Product.objects.create(tenant=Tenant.objects.get(slug="default"), name="Brood", sku="B-1")
        with self.assertRaises(CommandError):
            self._maak("Bakkerij Een", "een@example.com")
        self.assertFalse(Tenant.objects.filter(slug="bakkerij-een").exists())
