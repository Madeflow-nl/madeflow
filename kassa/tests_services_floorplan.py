"""Tests voor de bouwlaag van de plattegrond (muren, deuren, inrichting).

Dekt wat de zaal betrouwbaar moet houden: opslaan als hele set, weggelaten
elementen verdwijnen, tafels blijven ongemoeid, punten buiten de vloer worden
teruggeknipt, en een muur zonder lengte weigert.
"""

from __future__ import annotations

from typing import Any

from core.test_base import MadeFlowTestCase
from kassa.models import FLOOR_WIDTH, FloorElement
from kassa.services.floorplan import (
    FloorPlanError,
    element_state,
    floor_shape,
    floor_size,
    list_elements,
    save_elements,
    save_floor_size,
)
from kassa.services.tafelplan import list_tables, save_floor_plan


class FloorPlanTests(MadeFlowTestCase):
    def _muur(self, **overrides: Any) -> dict[str, Any]:
        rij: dict[str, Any] = {"kind": "muur", "x1": 0, "y1": 0, "x2": 500, "y2": 0}
        rij.update(overrides)
        return rij

    def test_muur_opslaan(self) -> None:
        [muur] = save_elements(tenant=self.tenant, actor=self.user, elementen=[self._muur()])

        self.assertEqual(muur.kind, "muur")
        self.assertEqual(len(list_elements(tenant=self.tenant)), 1)

    def test_lengte_in_meters(self) -> None:
        """500 eenheden is vier meter: het meetlint is 125 eenheden per meter."""
        [muur] = save_elements(tenant=self.tenant, actor=self.user, elementen=[self._muur()])

        self.assertEqual(muur.lengte_meter, 4.0)
        self.assertEqual(element_state(muur)["lengte_meter"], 4.0)

    def test_weggelaten_element_verdwijnt(self) -> None:
        save_elements(
            tenant=self.tenant,
            actor=self.user,
            elementen=[self._muur(), self._muur(y1=100, y2=100)],
        )

        save_elements(tenant=self.tenant, actor=self.user, elementen=[])

        self.assertEqual(list_elements(tenant=self.tenant), [])

    def test_bestaand_element_verplaatsen_houdt_hetzelfde_element(self) -> None:
        [muur] = save_elements(tenant=self.tenant, actor=self.user, elementen=[self._muur()])

        [verplaatst] = save_elements(
            tenant=self.tenant,
            actor=self.user,
            elementen=[self._muur(id=muur.pk, y1=300, y2=300)],
        )

        self.assertEqual(verplaatst.pk, muur.pk)
        self.assertEqual(verplaatst.y1, 300)
        self.assertEqual(FloorElement.objects.for_tenant(self.tenant).count(), 1)

    def test_bouwlaag_raakt_tafels_niet(self) -> None:
        save_floor_plan(
            tenant=self.tenant,
            actor=self.user,
            tafels=[{"naam": "Tafel 1", "pos_x": 100, "pos_y": 100, "shape": "rond", "seats": 2}],
        )

        save_elements(tenant=self.tenant, actor=self.user, elementen=[self._muur()])

        self.assertEqual([t.naam for t in list_tables(tenant=self.tenant)], ["Tafel 1"])

    def test_punt_buiten_de_vloer_wordt_teruggeknipt(self) -> None:
        [muur] = save_elements(
            tenant=self.tenant, actor=self.user, elementen=[self._muur(x2=99999)]
        )

        self.assertEqual(muur.x2, FLOOR_WIDTH)

    def test_muur_zonder_lengte_weigert(self) -> None:
        with self.assertRaises(FloorPlanError):
            save_elements(tenant=self.tenant, actor=self.user, elementen=[self._muur(x2=0, y2=0)])

    def test_blok_zonder_lengte_mag_wel(self) -> None:
        """Een plant is een blokje: die hoeft geen lengte te hebben zoals een muur."""
        [plant] = save_elements(
            tenant=self.tenant,
            actor=self.user,
            elementen=[{"kind": "plant", "x1": 40, "y1": 40, "x2": 40, "y2": 40}],
        )

        self.assertEqual(plant.kind, "plant")
        self.assertFalse(plant.is_lijn)

    def test_zonelabel_bewaart_zijn_naam(self) -> None:
        [label] = save_elements(
            tenant=self.tenant,
            actor=self.user,
            elementen=[
                {"kind": "zonelabel", "x1": 60, "y1": 40, "x2": 60, "y2": 40, "label": "Terras"}
            ],
        )

        self.assertEqual(label.label, "Terras")
        self.assertEqual(element_state(label)["label"], "Terras")
        self.assertNotIn("lengte_meter", element_state(label))

    def test_kleur_uit_het_palet_wordt_bewaard(self) -> None:
        [muur] = save_elements(
            tenant=self.tenant, actor=self.user, elementen=[self._muur(color="#452b17")]
        )

        self.assertEqual(muur.color, "#452b17")
        self.assertEqual(element_state(muur)["color"], "#452b17")

    def test_kleur_buiten_het_palet_weigert(self) -> None:
        """Vrije kleuren zouden een zaal uit het huis laten lopen."""
        with self.assertRaises(FloorPlanError):
            save_elements(
                tenant=self.tenant, actor=self.user, elementen=[self._muur(color="#ff00ff")]
            )

    def test_deur_kan_gespiegeld_staan(self) -> None:
        [deur] = save_elements(
            tenant=self.tenant,
            actor=self.user,
            elementen=[{"kind": "deur", "x1": 0, "y1": 0, "x2": 112, "y2": 0, "flip": True}],
        )

        self.assertTrue(deur.flip)
        self.assertTrue(element_state(deur)["flip"])

    def test_zaalmaat_zetten_en_teruglezen(self) -> None:
        save_floor_size(tenant=self.tenant, actor=self.user, breedte=1500, diepte=1500)

        self.assertEqual(floor_size(tenant=self.tenant), (1500, 1500))

    def test_te_kleine_zaal_weigert(self) -> None:
        with self.assertRaises(FloorPlanError):
            save_floor_size(tenant=self.tenant, actor=self.user, breedte=100, diepte=900)

    def test_te_grote_zaal_weigert(self) -> None:
        with self.assertRaises(FloorPlanError):
            save_floor_size(tenant=self.tenant, actor=self.user, breedte=1000, diepte=9000)

    def test_element_wordt_geknipt_op_de_ingestelde_zaal(self) -> None:
        """Een kleinere zaal knipt wat je opslaat, zodat niets buiten de vloer ligt."""
        save_floor_size(tenant=self.tenant, actor=self.user, breedte=500, diepte=500)

        [muur] = save_elements(tenant=self.tenant, actor=self.user, elementen=[self._muur(x2=900)])

        self.assertEqual(muur.x2, 500)

    def test_ronde_zaal_instellen(self) -> None:
        save_floor_size(tenant=self.tenant, actor=self.user, breedte=1000, diepte=1000, vorm="rond")

        self.assertEqual(floor_shape(tenant=self.tenant), "rond")
        self.assertEqual(floor_size(tenant=self.tenant), (1000, 1000))

    def test_onbekende_zaalvorm_weigert(self) -> None:
        with self.assertRaises(FloorPlanError):
            save_floor_size(
                tenant=self.tenant, actor=self.user, breedte=1000, diepte=900, vorm="driehoek"
            )
