from __future__ import annotations

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from customers.services.customer_create import (
    create_customer,
    customer_with_email_exists,
    find_customer_by_email,
)


class CustomerWithEmailExistsTests(TwoTenantTestCase):
    def test_returns_true_voor_bestaand_emailadres(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Jan", email="jan@example.com")
        self.assertTrue(customer_with_email_exists(self.tenant, "jan@example.com"))

    def test_match_is_hoofdletterongevoelig(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Jan", email="jan@example.com")
        self.assertTrue(customer_with_email_exists(self.tenant, "JAN@EXAMPLE.COM"))

    def test_returns_false_voor_onbekend_emailadres(self) -> None:
        self.assertFalse(customer_with_email_exists(self.tenant, "niemand@example.com"))

    def test_lege_email_telt_nooit_als_bestaand(self) -> None:
        self.assertFalse(customer_with_email_exists(self.tenant, ""))
        self.assertFalse(customer_with_email_exists(self.tenant, "   "))

    def test_klant_van_andere_tenant_telt_niet_als_bestaand(self) -> None:
        Customer.objects.create(
            tenant=self.other_tenant, name="Andere Jan", email="jan@example.com"
        )
        self.assertFalse(customer_with_email_exists(self.tenant, "jan@example.com"))


class FindCustomerByEmailTests(TwoTenantTestCase):
    def test_geeft_klant_terug_hoofdletterongevoelig(self) -> None:
        jan = Customer.objects.create(tenant=self.tenant, name="Jan", email="jan@example.com")
        self.assertEqual(find_customer_by_email(self.tenant, " JAN@example.com "), jan)

    def test_lege_email_matcht_nooit(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Zonder", email="")
        self.assertIsNone(find_customer_by_email(self.tenant, "  "))

    def test_sluit_eigen_klant_uit(self) -> None:
        jan = Customer.objects.create(tenant=self.tenant, name="Jan", email="jan@example.com")
        self.assertIsNone(
            find_customer_by_email(self.tenant, "jan@example.com", exclude_customer_id=jan.pk)
        )

    def test_klant_van_andere_tenant_matcht_niet(self) -> None:
        Customer.objects.create(
            tenant=self.other_tenant, name="Andere Jan", email="jan@example.com"
        )
        self.assertIsNone(find_customer_by_email(self.tenant, "jan@example.com"))


class CreateCustomerTests(TwoTenantTestCase):
    def test_maakt_nieuwe_klant_aan(self) -> None:
        klant = create_customer(
            tenant=self.tenant, name="Nieuwe Klant", email="nieuw@example.com", phone="0612"
        )
        self.assertIsNotNone(klant.pk)
        self.assertEqual(klant.tenant, self.tenant)
        self.assertEqual(klant.email, "nieuw@example.com")
        self.assertEqual(klant.phone, "0612")

    def test_schrijft_activity_log_bij_aanmaak(self) -> None:
        klant = create_customer(tenant=self.tenant, name="Logged", email="log@example.com")
        entry = ActivityLog.objects.get(
            tenant=self.tenant, action="customer_created", target_id=klant.id
        )
        self.assertEqual(entry.target_type, "customer")
        self.assertEqual(entry.target_label, klant.display_name)

    def test_bestaand_emailadres_geeft_bestaande_klant_terug_zonder_dubbel(self) -> None:
        bestaande = Customer.objects.create(
            tenant=self.tenant, name="Bestaand", email="dubbel@example.com"
        )
        teruggegeven = create_customer(
            tenant=self.tenant, name="Poging Twee", email="DUBBEL@example.com"
        )
        self.assertEqual(teruggegeven.pk, bestaande.pk)
        self.assertEqual(
            Customer.objects.for_tenant(self.tenant)
            .filter(email__iexact="dubbel@example.com")
            .count(),
            1,
        )

    def test_bestaande_klant_terug_logt_geen_nieuwe_aanmaak(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Bestaand", email="dubbel@example.com")
        create_customer(tenant=self.tenant, name="Poging Twee", email="dubbel@example.com")
        self.assertFalse(
            ActivityLog.objects.filter(tenant=self.tenant, action="customer_created").exists()
        )

    def test_lege_email_maakt_altijd_nieuw_record(self) -> None:
        eerste = create_customer(tenant=self.tenant, name="Eerste Anoniem", email="")
        tweede = create_customer(tenant=self.tenant, name="Tweede Anoniem", email="")
        self.assertNotEqual(eerste.pk, tweede.pk)

    def test_zelfde_email_andere_tenant_blokkeert_aanmaak_niet(self) -> None:
        create_customer(tenant=self.other_tenant, name="Andere", email="gedeeld@example.com")
        klant = create_customer(tenant=self.tenant, name="Eigen", email="gedeeld@example.com")
        self.assertEqual(klant.tenant, self.tenant)
        self.assertEqual(
            Customer.objects.for_tenant(self.tenant)
            .filter(email__iexact="gedeeld@example.com")
            .count(),
            1,
        )
