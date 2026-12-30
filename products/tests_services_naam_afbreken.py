"""Zachte afbreekpunten in productnamen voor de winkelkaart (docs/features/winkelweergave.md)."""

from __future__ import annotations

from django.test import RequestFactory

from api.serializers.webshop_catalog import ProductSerializer
from core.test_base import MadeFlowTestCase
from products.models.product import Product
from products.services.naam_afbreken import ZACHT_AFBREEKSTREEPJE, naam_met_afbreekpunten

Z = ZACHT_AFBREEKSTREEPJE


class NaamMetAfbreekpuntenTests(MadeFlowTestCase):
    def test_lange_samenstelling_krijgt_afbreekpunt(self) -> None:
        self.assertEqual(naam_met_afbreekpunten("Desemstarter"), f"Desem{Z}starter")
        self.assertEqual(naam_met_afbreekpunten("Deegschraper"), f"Deeg{Z}schraper")

    def test_bekende_staart_breekt_op_de_naad(self) -> None:
        # Niet "Bloemenho-ning": binnen "honing" geen afbreekpunt meer.
        uit = naam_met_afbreekpunten("Bloemenhoning")
        self.assertTrue(uit.endswith(f"{Z}honing"))
        self.assertNotIn(Z, uit.split(Z)[-1])
        self.assertEqual(naam_met_afbreekpunten("Digitale thermometer").split(Z)[-1], "meter")

    def test_korte_woorden_blijven_heel(self) -> None:
        # "busbrood" (8) breekt niet: "Starterspakket / busbrood", niet "bus-brood".
        uit = naam_met_afbreekpunten("Starterspakket busbrood")
        self.assertTrue(uit.endswith(" busbrood"))
        self.assertIn(Z, uit.split(" ")[0])

    def test_minstens_vier_letters_aan_de_randen(self) -> None:
        for naam in ["Amandelmeel", "Havervlokken", "Voorraadcontainer", "roestvrijstaal"]:
            with self.subTest(naam=naam):
                delen = naam_met_afbreekpunten(naam).split(Z)
                self.assertGreater(len(delen), 1)
                self.assertGreaterEqual(len(delen[0]), 4)
                self.assertGreaterEqual(len(delen[-1]), 4)

    def test_leestekens_en_cijfers_blijven_staan(self) -> None:
        uit = naam_met_afbreekpunten("Beslagkom roestvrijstaal, 1,4 liter")
        self.assertEqual(uit.replace(Z, ""), "Beslagkom roestvrijstaal, 1,4 liter")
        self.assertTrue(uit.endswith(", 1,4 liter"))

    def test_catalogus_geeft_naam_afbreek_naast_de_gewone_naam(self) -> None:
        product = Product.objects.create(name="Desemstarter", tenant=self.tenant)
        request = RequestFactory().get("/api/products/")
        data = ProductSerializer(product, context={"request": request}).data
        self.assertEqual(data["name"], "Desemstarter")
        self.assertEqual(data["naam_afbreek"], f"Desem{Z}starter")
