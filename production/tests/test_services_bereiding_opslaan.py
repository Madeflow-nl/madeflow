"""Bereidingsdagen en winkelbodem opslaan: de service als fail-closed vangnet."""

from __future__ import annotations

from datetime import time

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from production.models import BereidingsGroep, BereidingsVerkoopdag, Weekdag, WinkelBodem
from production.services.bereiding_opslaan import sla_groep_op, verwijder_groep, zet_bodem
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


class SlaGroepOpTests(BereidingInstellenBase):
    def test_nieuwe_groep_met_verkoopdagen(self) -> None:
        groep = self._vrijdag()
        self.assertEqual(groep.tenant, self.tenant)
        self.assertEqual(self._dagen(groep), [Weekdag.ZATERDAG, Weekdag.ZONDAG])

    def test_bijwerken_vervangt_de_verkoopdagen(self) -> None:
        groep = self._vrijdag()
        sla_groep_op(
            self.tenant,
            groep_id=groep.pk,
            bereidingsweekdag=Weekdag.VRIJDAG,
            vastlegtijd=time(7, 30),
            verkoopweekdagen=[Weekdag.ZATERDAG],
            actief=False,
        )
        groep.refresh_from_db()
        self.assertEqual(groep.vastlegtijd, time(7, 30))
        self.assertFalse(groep.actief)
        self.assertEqual(self._dagen(groep), [Weekdag.ZATERDAG])

    def test_verkoopdag_van_andere_groep_wordt_geweigerd(self) -> None:
        self._vrijdag()
        with self.assertRaises(ValidationError):
            sla_groep_op(
                self.tenant,
                groep_id=None,
                bereidingsweekdag=Weekdag.WOENSDAG,
                vastlegtijd=time(6, 0),
                verkoopweekdagen=[Weekdag.DONDERDAG, Weekdag.ZATERDAG],
                actief=True,
            )
        self.assertEqual(BereidingsGroep.objects.filter(tenant=self.tenant).count(), 1)

    def test_tweede_groep_op_dezelfde_bereidingsdag_wordt_geweigerd(self) -> None:
        self._vrijdag()
        with self.assertRaises(ValidationError):
            sla_groep_op(
                self.tenant,
                groep_id=None,
                bereidingsweekdag=Weekdag.VRIJDAG,
                vastlegtijd=time(6, 0),
                verkoopweekdagen=[Weekdag.MAANDAG],
                actief=True,
            )

    def test_zonder_verkoopdag_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            sla_groep_op(
                self.tenant,
                groep_id=None,
                bereidingsweekdag=Weekdag.VRIJDAG,
                vastlegtijd=time(6, 0),
                verkoopweekdagen=[],
                actief=True,
            )

    def test_groep_van_andere_tenant_is_niet_te_wijzigen(self) -> None:
        groep = self._vrijdag()
        with self.assertRaises(ValidationError):
            sla_groep_op(
                self.other_tenant,
                groep_id=groep.pk,
                bereidingsweekdag=Weekdag.VRIJDAG,
                vastlegtijd=time(9, 0),
                verkoopweekdagen=[Weekdag.ZATERDAG],
                actief=True,
            )
        groep.refresh_from_db()
        self.assertEqual(groep.vastlegtijd, time(6, 0))

    def test_verwijderen_alleen_binnen_de_eigen_tenant(self) -> None:
        groep = self._vrijdag()
        with self.assertRaises(ValidationError):
            verwijder_groep(self.other_tenant, groep.pk)
        verwijder_groep(self.tenant, groep.pk)
        self.assertFalse(BereidingsGroep.objects.exists())
        self.assertFalse(BereidingsVerkoopdag.objects.exists())


class ZetBodemTests(BereidingInstellenBase):
    def test_zetten_bijwerken_en_weghalen(self) -> None:
        zet_bodem(self.tenant, self.brood, 2)
        zet_bodem(self.tenant, self.brood, 3)
        self.assertEqual(WinkelBodem.objects.get(product=self.brood).minimum, 3)
        zet_bodem(self.tenant, self.brood, None)
        self.assertFalse(WinkelBodem.objects.exists())

    def test_product_van_andere_tenant_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            zet_bodem(self.tenant, self.vreemd, 2)

    def test_onder_nul_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            zet_bodem(self.tenant, self.brood, -1)


class LogboekTests(BereidingInstellenBase):
    def test_elke_wijziging_komt_in_het_logboek(self) -> None:
        from core.models import ActivityLog

        groep = self._vrijdag()
        zet_bodem(self.tenant, self.brood, 2, actor=self.user)
        zet_bodem(self.tenant, self.brood, None, actor=self.user)
        verwijder_groep(self.tenant, groep.pk, actor=self.user)
        labels = list(
            ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated")
            .order_by("pk")
            .values_list("target_label", flat=True)
        )
        self.assertEqual(
            labels,
            [
                "Bereidingsdag vrijdag",
                "Winkelbodem Proefbrood",
                "Winkelbodem Proefbrood weggehaald",
                "Bereidingsdag verwijderd",
            ],
        )
