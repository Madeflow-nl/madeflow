"""Tests voor het factuur-afstemscherm en het overnemen van de prijzen."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.urls import reverse

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    FactuurStatus,
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
    Supplier,
    SupplierIngredientAlias,
)


class FactuurAfstemmenPageTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = self.FIXED_NOW.date()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.speltbloem = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm="speltbloem",
            ingredient=self.speltbloem,
        )
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            factuurdatum=self.vandaag,
            totaal=Decimal("154.00"),
        )
        self.levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag - timedelta(days=3),
            status=LeveringStatus.BEVESTIGD,
        )
        self.leveringsregel = Leveringsregel.objects.create(
            levering=self.levering,
            ingredient=self.speltbloem,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            eenheid="zak",
        )
        self.url = reverse("sourcing:factuur_afstemmen_page", args=[self.factuur.pk])

    def _factuurregel(self, **velden: object) -> InkoopfactuurRegel:
        basis: dict[str, object] = {
            "factuur": self.factuur,
            "ruwe_naam": "Speltbloem",
            "hoeveelheid": Decimal("4"),
            "prijs": Decimal("38.50"),
            "prijs_soort": PrijsSoort.PER_STUK,
        }
        basis.update(velden)
        return InkoopfactuurRegel.objects.create(**basis)

    def test_scherm_toont_de_koppeling(self) -> None:
        self._factuurregel()

        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "klopt")

    def test_koppelen_gebeurt_bij_elk_bezoek(self) -> None:
        """Een levering die je ná de upload invoerde moet alsnog gevonden worden."""
        regel = self._factuurregel()

        self.client.get(self.url)

        regel.refresh_from_db()
        self.assertEqual(regel.leveringsregel, self.leveringsregel)

    def test_regel_zonder_levering_valt_op(self) -> None:
        """En biedt meteen de weg om hem alsnog te boeken."""
        self._factuurregel(ruwe_naam="Sesamzaad")

        resp = self.client.get(self.url)

        self.assertContains(resp, "Geen levering gevonden")
        self.assertContains(resp, "levering maken")

    def test_regel_zonder_aantal_krijgt_geen_groen_klopt(self) -> None:
        """Niet te vergelijken is geen bevestiging; anders leest een gat als 'in orde'."""
        self._factuurregel(hoeveelheid=None)

        resp = self.client.get(self.url)

        self.assertContains(resp, "aantal onbekend")
        self.assertNotContains(resp, "fc-chip-ok")

    def test_gelijk_aantal_blijft_gewoon_kloppen(self) -> None:
        self._factuurregel()

        resp = self.client.get(self.url)

        self.assertContains(resp, "fc-chip-ok")

    def test_wat_niet_op_de_factuur_staat_wordt_getoond(self) -> None:
        rogge = Ingredient.objects.get(tenant=self.tenant, name="Roggemeel")
        Leveringsregel.objects.create(
            levering=self.levering,
            ingredient=rogge,
            ruwe_naam="Roggemeel",
            hoeveelheid=Decimal("2"),
            eenheid="zak",
        )
        self._factuurregel()

        resp = self.client.get(self.url)

        self.assertContains(resp, "Wel ingevoerd, niet op deze factuur")
        self.assertContains(resp, "Roggemeel")

    def test_factuur_van_andere_tenant_bestaat_niet(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-factuur")
        vreemd = Inkoopfactuur.objects.create(tenant=andere)

        resp = self.client.get(reverse("sourcing:factuur_afstemmen_page", args=[vreemd.pk]))

        self.assertEqual(resp.status_code, 302)

    def test_login_vereist(self) -> None:
        self.client.logout()

        resp = self.client.get(self.url)

        self.assertIn(resp.status_code, (302, 403))


class FactuurPrijzenOvernemenTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant, supplier=self.supplier, factuurdatum=self.FIXED_NOW.date()
        )
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.FIXED_NOW.date(),
            status=LeveringStatus.BEVESTIGD,
        )
        self.leveringsregel = Leveringsregel.objects.create(
            levering=levering,
            ingredient=Ingredient.objects.get(tenant=self.tenant, name="Speltbloem"),
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            eenheid="zak",
        )
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            leveringsregel=self.leveringsregel,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            prijs=Decimal("38.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )
        self.url = reverse("sourcing:factuur_prijzen_overnemen", args=[self.factuur.pk])

    def test_prijzen_landen_op_de_levering(self) -> None:
        resp = self.client.post(self.url)

        self.assertEqual(resp.status_code, 302)
        self.leveringsregel.refresh_from_db()
        self.factuur.refresh_from_db()
        self.assertEqual(self.leveringsregel.inkoopprijs, Decimal("38.50"))
        self.assertEqual(self.factuur.status, FactuurStatus.VERWERKT)

    def test_alleen_via_post(self) -> None:
        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, 405)

    def test_factuur_van_andere_tenant_verandert_niets(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-prijzen")
        vreemd = Inkoopfactuur.objects.create(tenant=andere)

        resp = self.client.post(reverse("sourcing:factuur_prijzen_overnemen", args=[vreemd.pk]))

        vreemd.refresh_from_db()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(vreemd.status, FactuurStatus.CONCEPT)

    def test_login_vereist(self) -> None:
        self.client.logout()

        resp = self.client.post(self.url)

        self.leveringsregel.refresh_from_db()
        self.assertIsNone(self.leveringsregel.inkoopprijs)
        self.assertIn(resp.status_code, (302, 403))


class FacturenPageTests(MadeFlowTestCase):
    def test_overzicht_toont_de_factuur(self) -> None:
        supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        Inkoopfactuur.objects.create(tenant=self.tenant, supplier=supplier)

        resp = self.client.get(reverse("sourcing:facturen_page"))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Landgoud")

    def test_lege_lijst_zegt_dat_ook(self) -> None:
        resp = self.client.get(reverse("sourcing:facturen_page"))

        self.assertContains(resp, "Nog geen facturen ingelezen")


class FactuurregelLeveringMakenViewTests(FrozenTimeMixin, MadeFlowTestCase):
    """De inhaalslag vanaf het scherm: een factuurregel zonder levering alsnog boeken."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant, supplier=self.supplier, factuurdatum=self.FIXED_NOW.date()
        )
        self.regel = InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            ruwe_naam="Sesamzaad bio",
            hoeveelheid=Decimal("2"),
            eenheid="zak",
            prijs=Decimal("28.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )
        self.sesam = Ingredient.objects.create(tenant=self.tenant, name="Sesamzaad")
        self.url = reverse(
            "sourcing:factuurregel_levering_maken", args=[self.factuur.pk, self.regel.pk]
        )

    def test_levering_wordt_aangemaakt(self) -> None:
        resp = self.client.post(self.url, {"ingredient": self.sesam.pk})

        self.assertEqual(resp.status_code, 302)
        self.regel.refresh_from_db()
        self.assertIsNotNone(self.regel.leveringsregel)

    def test_zonder_ingredient_gebeurt_er_niets(self) -> None:
        resp = self.client.post(self.url, {})

        self.assertEqual(resp.status_code, 302)
        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.leveringsregel)

    def test_ingredient_van_andere_tenant_wordt_geweigerd(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-inhaal-view")
        vreemd = Ingredient.objects.create(tenant=andere, name="Vreemd zaad")

        self.client.post(self.url, {"ingredient": vreemd.pk})

        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.leveringsregel)

    def test_login_vereist(self) -> None:
        self.client.logout()

        resp = self.client.post(self.url, {"ingredient": self.sesam.pk})

        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.leveringsregel)
        self.assertIn(resp.status_code, (302, 403))


class FactuurLeverancierZettenTests(FrozenTimeMixin, MadeFlowTestCase):
    """De AI kan de kop mislezen; zonder correctie zoekt het scherm bij de verkeerde molen."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant, factuurdatum=self.FIXED_NOW.date()
        )
        self.url = reverse("sourcing:factuur_leverancier_zetten", args=[self.factuur.pk])

    def test_leverancier_wordt_gezet(self) -> None:
        resp = self.client.post(self.url, {"supplier": self.supplier.pk})

        self.assertEqual(resp.status_code, 302)
        self.factuur.refresh_from_db()
        self.assertEqual(self.factuur.supplier, self.supplier)

    def test_leverancier_van_andere_tenant_wordt_geweigerd(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-lev")
        vreemd = Supplier.objects.create(tenant=andere, name="Vreemde molen")

        self.client.post(self.url, {"supplier": vreemd.pk})

        self.factuur.refresh_from_db()
        self.assertIsNone(self.factuur.supplier)

    def test_zonder_keuze_gebeurt_er_niets(self) -> None:
        self.client.post(self.url, {})

        self.factuur.refresh_from_db()
        self.assertIsNone(self.factuur.supplier)

    def test_login_vereist(self) -> None:
        self.client.logout()

        self.client.post(self.url, {"supplier": self.supplier.pk})

        self.factuur.refresh_from_db()
        self.assertIsNone(self.factuur.supplier)
