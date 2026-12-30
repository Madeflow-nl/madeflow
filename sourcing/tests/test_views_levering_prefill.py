"""Tests voor de keuze- en voorstel-endpoints van het invoerscherm."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.urls import reverse

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier


class LeveringHandmatigOptiesViewTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("sourcing:levering_handmatig_opties")

    def test_geeft_vandaag_en_de_leveranciers(self) -> None:
        Supplier.objects.create(tenant=self.tenant, name="Landgoud")

        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["vandaag"], self.FIXED_NOW.date().isoformat())
        self.assertEqual([lev["naam"] for lev in body["leveranciers"]], ["Landgoud"])

    def test_elke_leverancier_draagt_zijn_eigen_voorstel_url(self) -> None:
        """De frontend bouwt zelf geen paden (zelfde afspraak als de wachtrij-feed)."""
        supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

        body = self.client.get(self.url).json()

        self.assertEqual(
            body["leveranciers"][0]["vorige_url"],
            reverse("sourcing:levering_handmatig_vorige", args=[supplier.pk]),
        )

    def test_login_vereist(self) -> None:
        self.client.logout()

        resp = self.client.get(self.url)

        self.assertIn(resp.status_code, (302, 403))


class LeveringHandmatigVorigeViewTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.url = reverse("sourcing:levering_handmatig_vorige", args=[self.supplier.pk])
        self.speltbloem = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")

    def test_vorige_levering_komt_terug_als_voorstel(self) -> None:
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.FIXED_NOW.date() - timedelta(days=6),
            status=LeveringStatus.BEVESTIGD,
        )
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.speltbloem,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4.000"),
            eenheid="zak",
            inhoud_per_stuk=Decimal("25.000"),
            inhoud_eenheid="kg",
        )

        body = self.client.get(self.url).json()

        self.assertEqual(body["leveringsdatum"], levering.leveringsdatum.isoformat())
        regel = body["regels"][0]
        self.assertEqual(regel["ingredient_id"], self.speltbloem.pk)
        self.assertEqual(regel["naam"], "Speltbloem")

    def test_getallen_komen_kort_terug(self) -> None:
        """4.000 leest als 4 in een invoerveld, niet als 4.000."""
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.FIXED_NOW.date(),
            status=LeveringStatus.BEVESTIGD,
        )
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.speltbloem,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4.000"),
            eenheid="zak",
            inhoud_per_stuk=Decimal("25.000"),
            inhoud_eenheid="kg",
        )

        regel = self.client.get(self.url).json()["regels"][0]

        self.assertEqual(regel["hoeveelheid"], "4")
        self.assertEqual(regel["inhoud_per_stuk"], "25")

    def test_zonder_historie_een_leeg_voorstel_geen_fout(self) -> None:
        """De eerste levering van een leverancier invoeren moet gewoon kunnen."""
        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"leveringsdatum": None, "regels": []})

    def test_leverancier_van_andere_tenant_bestaat_niet(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-vorige")
        vreemd = Supplier.objects.create(tenant=andere, name="Vreemd")

        resp = self.client.get(reverse("sourcing:levering_handmatig_vorige", args=[vreemd.pk]))

        self.assertEqual(resp.status_code, 404)
