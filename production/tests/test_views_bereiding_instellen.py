"""Tabblad Bereidingsdagen in de instellingen."""

from __future__ import annotations

from datetime import time

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from production.models import BereidingsGroep, Weekdag, WinkelBodem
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


class TabbladTests(BereidingInstellenBase):
    def test_tabblad_toont_bestaande_groep_en_lege_rij(self) -> None:
        self._vrijdag()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Deeg op vrijdag")
        self.assertContains(response, "Nieuwe bereidingsdag")

    def test_post_maakt_een_groep(self) -> None:
        response = self.client.post(
            self.url,
            {
                "action": "groep_opslaan",
                "groep_id": "",
                "bereidingsweekdag": "2",
                "vastlegtijd": "06:00",
                "verkoopweekdagen": ["3", "4"],
                "actief": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        groep = BereidingsGroep.objects.get(tenant=self.tenant)
        self.assertEqual(groep.bereidingsweekdag, Weekdag.WOENSDAG)
        self.assertEqual(self._dagen(groep), [Weekdag.DONDERDAG, Weekdag.VRIJDAG])

    def test_post_met_bezette_verkoopdag_slaat_niets_op(self) -> None:
        self._vrijdag()
        self.client.post(
            self.url,
            {
                "action": "groep_opslaan",
                "groep_id": "",
                "bereidingsweekdag": "2",
                "vastlegtijd": "06:00",
                "verkoopweekdagen": ["5"],
                "actief": "on",
            },
        )
        self.assertEqual(BereidingsGroep.objects.filter(tenant=self.tenant).count(), 1)

    def test_post_verwijdert_alleen_een_eigen_groep(self) -> None:
        vreemde = sla_groep_op(
            self.other_tenant,
            groep_id=None,
            bereidingsweekdag=Weekdag.VRIJDAG,
            vastlegtijd=time(6, 0),
            verkoopweekdagen=[Weekdag.ZATERDAG],
            actief=True,
        )
        self.client.post(self.url, {"action": "groep_verwijderen", "groep_id": vreemde.pk})
        self.assertTrue(BereidingsGroep.objects.filter(pk=vreemde.pk).exists())

    def test_post_zet_en_verwijdert_een_bodem(self) -> None:
        self.client.post(
            self.url, {"action": "bodem_opslaan", "product": self.brood.pk, "minimum": "2"}
        )
        self.assertEqual(WinkelBodem.objects.get(product=self.brood).minimum, 2)
        self.client.post(self.url, {"action": "bodem_opslaan", "product": self.brood.pk})
        self.assertFalse(WinkelBodem.objects.exists())

    def test_post_bodem_voor_product_van_andere_tenant_faalt(self) -> None:
        self.client.post(
            self.url, {"action": "bodem_opslaan", "product": self.vreemd.pk, "minimum": "2"}
        )
        self.assertFalse(WinkelBodem.objects.exists())

    def test_onbekende_actie_slaat_niets_op(self) -> None:
        self.client.post(self.url, {"action": "iets_anders"})
        self.assertFalse(BereidingsGroep.objects.exists())

    def test_post_zet_de_schakelaar_aan_en_uit(self) -> None:
        self.client.post(self.url, {"action": "schakelaar", "bereiding_actief": "on"})
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.bereiding_actief)
        self.client.post(self.url, {"action": "schakelaar"})
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.bereiding_actief)

    def test_post_wijst_de_winkel_aan_en_haalt_hem_weg(self) -> None:
        from orders.models import PickupLocation
        from orders.services.winkel_open import winkellocatie

        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Proefwinkel")
        vreemd = PickupLocation.objects.create(tenant=self.other_tenant, name="Vreemd")
        self.client.post(self.url, {"action": "winkellocatie", "locatie": vreemd.pk})
        self.assertIsNone(winkellocatie(self.tenant))
        self.client.post(self.url, {"action": "winkellocatie", "locatie": winkel.pk})
        self.assertEqual(winkellocatie(self.tenant), winkel)
        self.assertContains(self.client.get(self.url), "selected")
        self.client.post(self.url, {"action": "winkellocatie", "locatie": ""})
        self.assertIsNone(winkellocatie(self.tenant))

    def test_post_zet_de_openbare_stand_aan_en_uit(self) -> None:
        self.client.post(
            self.url,
            {"action": "schakelaar", "bereiding_actief": "on", "vandaag_te_koop_publiek": "on"},
        )
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.vandaag_te_koop_publiek)
        self.client.post(self.url, {"action": "schakelaar", "bereiding_actief": "on"})
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.vandaag_te_koop_publiek)
        self.assertTrue(self.tenant.bereiding_actief)


class VolgtDeegpottenTests(BereidingInstellenBase):
    def setUp(self) -> None:
        super().setUp()
        from products.models import DoughPool

        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        DoughPool.objects.create(
            tenant=self.tenant,
            name="Wit",
            bake_schedule={
                str(dag): {
                    "bakes": dag == 5,
                    "kilos": "50.000" if dag == 5 else "0",
                    "serves": [6, 7] if dag == 5 else [],
                }
                for dag in range(1, 8)
            },
        )

    def test_tabblad_toont_dagen_uit_deegpot_zonder_dagformulier(self) -> None:
        response = self.client.get(self.url)
        self.assertContains(response, "Deeg op vrijdag, voor zaterdag en zondag")
        self.assertNotContains(response, "Nieuwe bereidingsdag")
        self.assertNotContains(response, 'name="verkoopweekdagen"')

    def test_tijdstip_opslaan_maakt_de_groep_uit_de_deegpot(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "vastlegtijd_opslaan",
                "bereidingsweekdag": Weekdag.VRIJDAG,
                "vastlegtijd": "05:30",
            },
        )
        groep = BereidingsGroep.objects.get(tenant=self.tenant)
        self.assertEqual(groep.vastlegtijd, time(5, 30))
        self.assertEqual(self._dagen(groep), [Weekdag.ZATERDAG, Weekdag.ZONDAG])

    def test_dagen_met_de_hand_zetten_wordt_geweigerd(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "groep_opslaan",
                "bereidingsweekdag": Weekdag.MAANDAG,
                "vastlegtijd": "06:00",
                "verkoopweekdagen": [Weekdag.DINSDAG],
                "actief": "on",
            },
        )
        self.assertFalse(BereidingsGroep.objects.filter(tenant=self.tenant).exists())

    def test_schakelaar_aan_neemt_de_dagen_over(self) -> None:
        self.client.post(self.url, {"action": "schakelaar", "bereiding_actief": "on"})
        groep = BereidingsGroep.objects.get(tenant=self.tenant)
        self.assertEqual(self._dagen(groep), [Weekdag.ZATERDAG, Weekdag.ZONDAG])

    def test_post_zet_reserveren_aan_met_vastlegtijd(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "schakelaar",
                "vandaag_te_koop_publiek": "on",
                "vandaag_reserveren": "on",
                "reserveer_minuten": "8",
            },
        )
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.vandaag_reserveren)
        self.assertEqual(self.tenant.reserveer_minuten, 8)
        self.assertContains(self.client.get(self.url), "Klanten laten reserveren en direct betalen")

    def test_reserveren_zonder_venster_of_buiten_grenzen_wordt_geweigerd(self) -> None:
        self.client.post(self.url, {"action": "schakelaar", "vandaag_reserveren": "on"})
        self.client.post(
            self.url,
            {
                "action": "schakelaar",
                "vandaag_te_koop_publiek": "on",
                "vandaag_reserveren": "on",
                "reserveer_minuten": "45",
            },
        )
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.vandaag_reserveren)
        self.assertEqual(self.tenant.reserveer_minuten, 5)
