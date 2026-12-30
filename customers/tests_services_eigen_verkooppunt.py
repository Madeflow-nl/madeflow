"""Eigen verkooppunten: systeemklant per punt naast de toonbankklant.

Een bakkerij die voor haar eigen markt of tweede winkel bestelt, krijgt per punt
een verborgen systeemklant. De toonbankklant moet daarnaast gewoon blijven werken:
vóór deze reeks zocht ``get_or_create_counter_customer`` op ``is_system`` alleen,
en een tweede systeemklant gaf dan ``MultipleObjectsReturned``.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.forms.models import modelform_factory

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.forms import CustomerCreateForm, CustomerEditForm
from customers.models import Customer
from customers.services import get_or_create_counter_customer, systeemklant_voor_punt
from orders.models import PickupLocation


class _PuntBasis(TwoTenantTestCase):
    def _punt(self, naam: str = "Markt Teststad", tenant: Tenant | None = None) -> PickupLocation:
        return PickupLocation.objects.create(
            tenant=tenant or self.tenant, name=naam, is_eigen_verkooppunt=True
        )


class ToonbankklantNaastPuntTests(_PuntBasis):
    def test_toonbankklant_blijft_vindbaar_naast_interne_systeemklant(self) -> None:
        toonbank = get_or_create_counter_customer(self.tenant)
        systeemklant_voor_punt(self._punt())

        self.assertEqual(get_or_create_counter_customer(self.tenant), toonbank)
        self.assertEqual(toonbank.system_kind, "counter")

    def test_toonbankklant_wordt_aangemaakt_als_er_alleen_een_punt_is(self) -> None:
        intern = systeemklant_voor_punt(self._punt())

        toonbank = get_or_create_counter_customer(self.tenant)

        self.assertNotEqual(toonbank, intern)
        self.assertEqual(toonbank.name, "Toonbankverkoop")


class SysteemklantVoorPuntTests(_PuntBasis):
    def test_een_systeemklant_per_punt_met_de_naam_van_het_punt(self) -> None:
        punt = self._punt()

        klant = systeemklant_voor_punt(punt)

        self.assertEqual(systeemklant_voor_punt(punt), klant)
        self.assertTrue(klant.is_system)
        self.assertEqual(klant.system_kind, "intern")
        self.assertEqual(klant.name, "Markt Teststad")
        self.assertEqual(klant.tenant, self.tenant)

    def test_twee_punten_twee_systeemklanten(self) -> None:
        markt = systeemklant_voor_punt(self._punt("Markt Teststad"))
        winkel = systeemklant_voor_punt(self._punt("Winkel Teststad"))

        self.assertNotEqual(markt, winkel)

    def test_gewone_afhaallocatie_weigert(self) -> None:
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Afhaalpunt")

        with self.assertRaises(ValueError):
            systeemklant_voor_punt(locatie)

    def test_tweede_interne_klant_op_hetzelfde_punt_kan_niet(self) -> None:
        punt = self._punt()
        systeemklant_voor_punt(punt)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Customer.objects.create(
                tenant=self.tenant,
                name="Dubbel",
                is_system=True,
                system_kind="intern",
                eigen_verkooppunt=punt,
            )

    def test_interne_klant_zonder_punt_kan_niet(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Customer.objects.create(
                tenant=self.tenant, name="Los", is_system=True, system_kind="intern"
            )


class TenantGrensTests(_PuntBasis):
    def test_punt_van_andere_bakkerij_is_niet_te_koppelen(self) -> None:
        vreemd_punt = self._punt("Markt Elders", tenant=self.other_tenant)
        klant = Customer(
            tenant=self.tenant,
            name="Markt Elders",
            is_system=True,
            system_kind="intern",
            eigen_verkooppunt=vreemd_punt,
            price_category=self.price_category,
        )

        with self.assertRaises(ValidationError):
            klant.full_clean()

    def test_systeemklant_hoort_bij_de_bakkerij_van_het_punt(self) -> None:
        klant = systeemklant_voor_punt(self._punt("Markt Elders", tenant=self.other_tenant))

        self.assertEqual(klant.tenant, self.other_tenant)


class FormulierTests(_PuntBasis):
    def test_geen_klantformulier_kent_het_systeemveld(self) -> None:
        for form in (CustomerCreateForm, CustomerEditForm):
            self.assertNotIn("system_kind", form.base_fields)
            self.assertNotIn("eigen_verkooppunt", form.base_fields)

    def test_ook_een_modelform_met_alle_velden_slaat_ze_over(self) -> None:
        """``editable=False``: een generiek ModelForm kan ze niet zetten."""
        form = modelform_factory(Customer, fields="__all__")
        self.assertNotIn("system_kind", form.base_fields)
        self.assertNotIn("eigen_verkooppunt", form.base_fields)


class KolomstandaardTests(TwoTenantTestCase):
    """Oude code zonder de nieuwe velden maakt nog klanten en locaties aan (koude blik 18 dec, punt 2).

    In het deploy-venster en na terugdraaien schrijft code die de kolommen niet kent;
    zonder standaard in de database geeft dat een NOT NULL-fout bij afrekenen.
    """

    def test_soort_systeemklant_heeft_een_standaard_in_de_database(self) -> None:
        self.assertEqual(Customer._meta.get_field("system_kind").db_default, "counter")

    def test_vinkje_eigen_verkooppunt_heeft_een_standaard_in_de_database(self) -> None:
        self.assertIs(PickupLocation._meta.get_field("is_eigen_verkooppunt").db_default, False)
