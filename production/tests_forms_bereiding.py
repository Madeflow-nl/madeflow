"""Formulieren voor bereidingsdagen en winkelbodem: de buitendeur."""

from __future__ import annotations

from datetime import time

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from production.forms import (
    BereidingSchakelaarForm,
    BereidingsGroepForm,
    VerwijderBereidingsGroepForm,
    WinkelBodemForm,
    WinkellocatieForm,
    WinkelTellingForm,
)
from production.models import BereidingsGroep, Weekdag
from production.services.bereiding_opslaan import sla_groep_op
from products.models import Product


class BereidingInstellenBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "bereiding"})
        self.brood = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        self.vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)

    def _vrijdag(self) -> BereidingsGroep:
        return sla_groep_op(
            self.tenant,
            groep_id=None,
            bereidingsweekdag=Weekdag.VRIJDAG,
            vastlegtijd=time(6, 0),
            verkoopweekdagen=[Weekdag.ZATERDAG, Weekdag.ZONDAG],
            actief=True,
        )

    def _dagen(self, groep: BereidingsGroep) -> list[int]:
        return sorted(groep.verkoopdagen.values_list("weekdag", flat=True))


class FormulierTests(BereidingInstellenBase):
    def test_groepformulier_weigert_tijd_buiten_de_dag(self) -> None:
        form = BereidingsGroepForm(
            {"bereidingsweekdag": "4", "vastlegtijd": "25:00", "verkoopweekdagen": ["5"]},
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("vastlegtijd", form.errors)

    def test_groepformulier_eist_een_verkoopdag(self) -> None:
        form = BereidingsGroepForm(
            {"bereidingsweekdag": "4", "vastlegtijd": "06:00"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("verkoopweekdagen", form.errors)

    def test_bodemformulier_weigert_product_van_andere_tenant(self) -> None:
        form = WinkelBodemForm({"product": self.vreemd.pk, "minimum": "2"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("product", form.errors)

    def test_bodemformulier_weigert_negatief(self) -> None:
        form = WinkelBodemForm({"product": self.brood.pk, "minimum": "-1"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("minimum", form.errors)

    def test_verwijderformulier_eist_een_geldig_id(self) -> None:
        self.assertFalse(VerwijderBereidingsGroepForm({}, tenant=self.tenant).is_valid())
        self.assertFalse(
            VerwijderBereidingsGroepForm({"groep_id": "0"}, tenant=self.tenant).is_valid()
        )
        self.assertTrue(
            VerwijderBereidingsGroepForm({"groep_id": "5"}, tenant=self.tenant).is_valid()
        )

    def test_schakelaarformulier_leest_aan_en_uit(self) -> None:
        aan = BereidingSchakelaarForm({"bereiding_actief": "on"}, tenant=self.tenant)
        uit = BereidingSchakelaarForm({}, tenant=self.tenant)
        self.assertTrue(aan.is_valid() and aan.cleaned_data["bereiding_actief"])
        self.assertTrue(uit.is_valid() and not uit.cleaned_data["bereiding_actief"])
        self.assertFalse(uit.cleaned_data["vandaag_te_koop_publiek"])
        publiek = BereidingSchakelaarForm({"vandaag_te_koop_publiek": "on"}, tenant=self.tenant)
        self.assertTrue(publiek.is_valid() and publiek.cleaned_data["vandaag_te_koop_publiek"])

    def test_winkellocatieformulier_weigert_locatie_van_andere_tenant(self) -> None:
        from orders.models import PickupLocation

        eigen = PickupLocation.objects.create(tenant=self.tenant, name="Proefwinkel")
        vreemd = PickupLocation.objects.create(tenant=self.other_tenant, name="Vreemd")
        goed = WinkellocatieForm({"locatie": eigen.pk}, tenant=self.tenant)
        self.assertTrue(goed.is_valid() and goed.cleaned_data["locatie"] == eigen)
        self.assertFalse(WinkellocatieForm({"locatie": vreemd.pk}, tenant=self.tenant).is_valid())
        leeg = WinkellocatieForm({}, tenant=self.tenant)
        self.assertTrue(leeg.is_valid() and leeg.cleaned_data["locatie"] is None)

    def test_tellingformulier_weigert_negatief_en_vreemd_product(self) -> None:
        goed = WinkelTellingForm({"product": self.brood.pk, "geteld": "0"}, tenant=self.tenant)
        self.assertTrue(goed.is_valid() and goed.cleaned_data["geteld"] == 0)
        negatief = WinkelTellingForm({"product": self.brood.pk, "geteld": "-1"}, tenant=self.tenant)
        self.assertFalse(negatief.is_valid())
        vreemd = WinkelTellingForm({"product": self.vreemd.pk, "geteld": "1"}, tenant=self.tenant)
        self.assertFalse(vreemd.is_valid())
        self.assertFalse(
            WinkelTellingForm({"product": self.brood.pk}, tenant=self.tenant).is_valid()
        )


class ReserveerSchakelaarFormTests(BereidingInstellenBase):
    def test_reserveren_vraagt_het_venster(self) -> None:
        from production.forms import BereidingSchakelaarForm

        form = BereidingSchakelaarForm({"vandaag_reserveren": "on"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("vandaag_reserveren", form.errors)
        goed = BereidingSchakelaarForm(
            {"vandaag_te_koop_publiek": "on", "vandaag_reserveren": "on", "reserveer_minuten": "5"},
            tenant=self.tenant,
        )
        self.assertTrue(goed.is_valid(), goed.errors)
