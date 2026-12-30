"""Klanten samenvoegen (docs/features/klanten-samenvoegen.md)."""

from __future__ import annotations

import datetime
from decimal import Decimal

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from customers.forms_merge import CustomerMergeForm
from customers.models import Address, Customer
from customers.services.customer_merge import (
    SamenvoegenGeweigerd,
    samenvoeg_overzicht,
    voeg_klanten_samen,
)
from orders.models import Order

TIJD = datetime.datetime(2026, 10, 5, 9, 0, tzinfo=datetime.UTC)


class SamenvoegBasis(TwoTenantTestCase):
    """``self.customer`` is het doel (goede adres); ``self.bron`` het dubbele record."""

    def setUp(self) -> None:
        super().setUp()
        self.bron = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="tset@example.com", phone="0612345678"
        )

    def _order(self, klant: Customer, nummer: str) -> Order:
        return Order.objects.create(
            tenant=klant.tenant,
            customer=klant,
            order_number=nummer,
            order_date=TIJD,
            total=Decimal("12.50"),
            fulfilment_type="delivery",
            delivery_date=datetime.date(2026, 10, 8),
        )


class VoegKlantenSamenTests(SamenvoegBasis):
    def test_bestellingen_van_de_bron_verhuizen_naar_het_doel(self) -> None:
        order = self._order(self.bron, "T-1")
        eigen = self._order(self.customer, "T-2")

        doel = voeg_klanten_samen(
            tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.customer.pk
        )

        self.assertEqual(doel.pk, self.customer.pk)
        order.refresh_from_db()
        eigen.refresh_from_db()
        self.assertEqual(order.customer_id, self.customer.pk)
        self.assertEqual(eigen.customer_id, self.customer.pk)

    def test_bron_wordt_gearchiveerd_met_leeg_adres_en_spoor_in_de_notitie(self) -> None:
        voeg_klanten_samen(tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.customer.pk)

        self.bron.refresh_from_db()
        self.assertTrue(self.bron.is_archived)
        self.assertEqual(self.bron.email, "")
        self.assertIn("tset@example.com", self.bron.note)
        self.assertIn(f"nr. {self.customer.pk}", self.bron.note)

    def test_doel_houdt_eigen_gegevens_en_krijgt_alleen_lege_velden_aangevuld(self) -> None:
        self.customer.company_name = "Eigen BV"
        self.customer.save(update_fields=["company_name"])
        self.bron.company_name = "Andere BV"
        self.bron.save(update_fields=["company_name"])

        voeg_klanten_samen(tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.customer.pk)

        self.customer.refresh_from_db()
        self.assertEqual(self.customer.email, "test@example.com")
        self.assertEqual(self.customer.company_name, "Eigen BV")
        self.assertEqual(self.customer.phone, "0612345678")

    def test_adres_verhuist_alleen_als_het_doel_die_soort_nog_niet_heeft(self) -> None:
        Address.objects.create(customer=self.customer, kind="billing", address_1="Doelstraat 1")
        Address.objects.create(customer=self.bron, kind="billing", address_1="Bronstraat 1")
        Address.objects.create(customer=self.bron, kind="shipping", address_1="Bronstraat 2")

        voeg_klanten_samen(tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.customer.pk)

        adressen = dict(
            Address.objects.filter(customer=self.customer).values_list("kind", "address_1")
        )
        self.assertEqual(adressen, {"billing": "Doelstraat 1", "shipping": "Bronstraat 2"})
        self.assertEqual(Address.objects.filter(customer=self.bron).count(), 1)

    def test_samenvoeging_staat_in_het_logboek_van_het_doel(self) -> None:
        self._order(self.bron, "T-1")

        voeg_klanten_samen(
            tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.customer.pk, actor=self.user
        )

        log = ActivityLog.objects.get(tenant=self.tenant, action="customer_merged")
        self.assertEqual(log.target_id, self.customer.pk)
        self.assertEqual(log.changes["bron_email"], "tset@example.com")
        self.assertEqual(log.changes["bestellingen"], 1)

    def test_bron_met_webshop_account_wordt_geweigerd_en_er_wijzigt_niets(self) -> None:
        user = User.objects.create_user(username="tset@example.com")
        CustomerAccount.objects.create(user=user, customer=self.bron, tenant=self.tenant)
        order = self._order(self.bron, "T-1")

        with self.assertRaises(SamenvoegenGeweigerd):
            voeg_klanten_samen(tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.customer.pk)

        order.refresh_from_db()
        self.bron.refresh_from_db()
        self.assertEqual(order.customer_id, self.bron.pk)
        self.assertFalse(self.bron.is_archived)
        self.assertEqual(self.bron.email, "tset@example.com")

    def test_klant_met_zichzelf_samenvoegen_wordt_geweigerd(self) -> None:
        with self.assertRaises(SamenvoegenGeweigerd):
            voeg_klanten_samen(tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.bron.pk)

    def test_gearchiveerd_doel_wordt_geweigerd(self) -> None:
        self.customer.is_archived = True
        self.customer.save(update_fields=["is_archived"])

        with self.assertRaises(SamenvoegenGeweigerd):
            voeg_klanten_samen(tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.customer.pk)

    def test_klant_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        order = self._order(self.bron, "T-1")

        with self.assertRaises(SamenvoegenGeweigerd):
            voeg_klanten_samen(
                tenant=self.tenant, bron_id=self.bron.pk, doel_id=self.other_customer.pk
            )
        with self.assertRaises(SamenvoegenGeweigerd):
            voeg_klanten_samen(
                tenant=self.other_tenant, bron_id=self.bron.pk, doel_id=self.other_customer.pk
            )

        order.refresh_from_db()
        self.assertEqual(order.customer_id, self.bron.pk)


class SamenvoegOverzichtTests(SamenvoegBasis):
    def test_overzicht_telt_wat_verhuist_en_wijzigt_niets(self) -> None:
        self._order(self.bron, "T-1")
        Address.objects.create(customer=self.bron, kind="billing", address_1="Bronstraat 1")

        overzicht = samenvoeg_overzicht(tenant=self.tenant, bron=self.bron, doel=self.customer)

        self.assertTrue(overzicht.mag)
        self.assertEqual((overzicht.bestellingen, overzicht.adressen), (1, 1))
        self.bron.refresh_from_db()
        self.assertFalse(self.bron.is_archived)

    def test_overzicht_noemt_de_blokkade_bij_een_account(self) -> None:
        user = User.objects.create_user(username="tset@example.com")
        CustomerAccount.objects.create(user=user, customer=self.bron, tenant=self.tenant)

        overzicht = samenvoeg_overzicht(tenant=self.tenant, bron=self.bron, doel=self.customer)

        self.assertFalse(overzicht.mag)
        self.assertIn("webshop-account", overzicht.blokkades[0])


class CustomerMergeFormTests(SamenvoegBasis):
    def test_andere_klant_van_dezelfde_bakkerij_is_geldig(self) -> None:
        form = CustomerMergeForm(
            {"doel": self.customer.pk}, tenant=self.tenant, bron_id=self.bron.pk
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.doel_klant, self.customer)

    def test_zichzelf_en_klant_van_andere_bakkerij_zijn_ongeldig(self) -> None:
        for doel in (self.bron.pk, self.other_customer.pk, ""):
            form = CustomerMergeForm({"doel": doel}, tenant=self.tenant, bron_id=self.bron.pk)
            self.assertFalse(form.is_valid(), doel)
