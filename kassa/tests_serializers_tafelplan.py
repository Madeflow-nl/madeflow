"""Tests voor de tafelplan-serializers (de buitendeuren van de zaal).

Apart van ``tests_serializers`` gehouden: dat bestand liep tegen de
bestandsgrens aan en de zaal heeft inmiddels genoeg buitendeuren om zelf een
plek te verdienen.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from django.test import RequestFactory, override_settings

from core.test_base import MadeFlowTestCase
from kassa.serializers import (
    FloorElementsSerializer,
    FloorPlanSerializer,
    FloorSizeSerializer,
    TableBitcoinStartSerializer,
    TableCancelSerializer,
    TableEditLinesSerializer,
    TableLinesSerializer,
    TableMergeSerializer,
    TableMoveSerializer,
    TableOpenSerializer,
    TablePaymentCancelSerializer,
    TablePinStartSerializer,
    TableQrStartSerializer,
    TableReceiptSerializer,
    TableReleaseSerializer,
    TableSettleSerializer,
    TableSplitPaySerializer,
    TableTipSerializer,
    _DeelbedragSerializer,
    _FloorElementSerializer,
    _FloorPlanTableSerializer,
    _TableLineEditSerializer,
)
from products.models import Product


@override_settings(ALLOWED_HOSTS=["*"])
class TafelplanSerializerTests(MadeFlowTestCase):
    """Buitendeur van het tafelplan: het plan zelf en de drie tafel-acties."""

    def setUp(self) -> None:
        super().setUp()
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Coupe",
            is_active=True,
            vat_category=self.vat_laag,
        )

    def _tafel(self, **overrides: object) -> dict[str, object]:
        rij: dict[str, object] = {
            "naam": "Tafel 1",
            "pos_x": 200,
            "pos_y": 300,
            "shape": "rond",
            "seats": 2,
            "size_x": 110,
            "size_y": 110,
        }
        rij.update(overrides)
        return rij

    def _plan(self, tafels: list[dict[str, object]]) -> FloorPlanSerializer:
        return FloorPlanSerializer(data={"tafels": tafels}, context={"request": self.request})

    def test_plan_met_een_tafel_is_geldig(self) -> None:
        s = self._plan([self._tafel()])

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["tafels"][0]["naam"], "Tafel 1")

    def test_leeg_plan_mag(self) -> None:
        """Alle tafels weghalen is een geldige wens; de service bewaakt bezet."""
        s = self._plan([])

        self.assertTrue(s.is_valid(), s.errors)

    def test_positie_buiten_het_vlak_weigert(self) -> None:
        """Buiten de vloer (breder dan 1000 eenheden) hoort een tafel niet."""
        s = self._plan([self._tafel(pos_x=1400)])

        self.assertFalse(s.is_valid())
        self.assertIn("tafels", s.errors)

    def test_twee_tafels_met_dezelfde_naam_weigeren(self) -> None:
        s = self._plan([self._tafel(), self._tafel(naam="tafel 1")])

        self.assertFalse(s.is_valid())
        self.assertIn("tafels", s.errors)

    def test_lege_naam_weigert(self) -> None:
        s = self._plan([self._tafel(naam="   ")])

        self.assertFalse(s.is_valid())

    def test_naam_wordt_getrimd(self) -> None:
        s = self._plan([self._tafel(naam="  Terras 2  ")])

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["tafels"][0]["naam"], "Terras 2")

    def test_losse_tafelregel_krijgt_standaard_vorm_en_stoelen(self) -> None:
        """De rij-serializer vult rond en 2 stoelen in als de UI niets meestuurt."""
        s = _FloorPlanTableSerializer(data={"naam": "Bar", "pos_x": 5, "pos_y": 5})

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["shape"], "rond")
        self.assertEqual(s.validated_data["seats"], 2)

    def test_tafel_te_klein_weigert(self) -> None:
        """Onder de ondergrens is het bedrag op de tafel niet meer te lezen."""
        s = self._plan([self._tafel(size_x=10)])

        self.assertFalse(s.is_valid())

    def test_tafel_zonder_maat_krijgt_de_standaardmaat(self) -> None:
        rij = self._tafel()
        del rij["size_x"]
        del rij["size_y"]
        s = self._plan([rij])

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["tafels"][0]["size_x"], 110)

    def test_tafel_openen_vereist_regels(self) -> None:
        s = TableOpenSerializer(
            data={"table_id": 1, "lines": [], "idempotency_key": str(uuid4())},
            context={"request": self.request},
        )

        self.assertFalse(s.is_valid())

    def test_tafel_openen_met_een_productregel(self) -> None:
        s = TableOpenSerializer(
            data={
                "table_id": 1,
                "lines": [{"product_id": self.product.pk, "quantity": 2}],
                "idempotency_key": str(uuid4()),
            },
            context={"request": self.request},
        )

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["lines"][0]["quantity"], 2)

    def test_bijbestellen_vereist_sleutel(self) -> None:
        s = TableLinesSerializer(
            data={"table_id": 1, "lines": [{"product_id": self.product.pk, "quantity": 1}]},
            context={"request": self.request},
        )

        self.assertFalse(s.is_valid())
        self.assertIn("idempotency_key", s.errors)

    def test_afrekenen_met_contant_is_geldig(self) -> None:
        s = TableSettleSerializer(
            data={"table_id": 1, "method": "contant"}, context={"request": self.request}
        )

        self.assertTrue(s.is_valid(), s.errors)

    def test_afrekenen_met_onbekende_methode_weigert(self) -> None:
        s = TableSettleSerializer(
            data={"table_id": 1, "method": "bitcoin"}, context={"request": self.request}
        )

        self.assertFalse(s.is_valid())
        self.assertIn("method", s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class FloorElementsSerializerTests(MadeFlowTestCase):
    """Buitendeur van de bouwlaag: muren, deuren en inrichting van de zaal."""

    def setUp(self) -> None:
        super().setUp()
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _serializer(self, elementen: list[dict[str, object]]) -> FloorElementsSerializer:
        return FloorElementsSerializer(
            data={"elementen": elementen}, context={"request": self.request}
        )

    def test_muur_is_geldig(self) -> None:
        s = self._serializer([{"kind": "muur", "x1": 0, "y1": 0, "x2": 500, "y2": 0}])

        self.assertTrue(s.is_valid(), s.errors)

    def test_kale_vloer_mag(self) -> None:
        s = self._serializer([])

        self.assertTrue(s.is_valid(), s.errors)

    def test_muur_zonder_lengte_weigert(self) -> None:
        s = self._serializer([{"kind": "muur", "x1": 40, "y1": 40, "x2": 40, "y2": 40}])

        self.assertFalse(s.is_valid())

    def test_plant_zonder_lengte_mag(self) -> None:
        s = self._serializer([{"kind": "plant", "x1": 40, "y1": 40, "x2": 40, "y2": 40}])

        self.assertTrue(s.is_valid(), s.errors)

    def test_punt_buiten_de_vloer_weigert(self) -> None:
        s = self._serializer([{"kind": "muur", "x1": 0, "y1": 0, "x2": 5000, "y2": 0}])

        self.assertFalse(s.is_valid())

    def test_onbekend_soort_weigert(self) -> None:
        s = self._serializer([{"kind": "zwembad", "x1": 0, "y1": 0, "x2": 100, "y2": 0}])

        self.assertFalse(s.is_valid())

    def test_losse_element_serializer_vult_leeg_label(self) -> None:
        s = _FloorElementSerializer(data={"kind": "muur", "x1": 0, "y1": 0, "x2": 100, "y2": 0})

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["label"], "")


@override_settings(ALLOWED_HOSTS=["*"])
class FloorSizeSerializerTests(MadeFlowTestCase):
    """Buitendeur voor de afmeting van de zaal."""

    def _serializer(self, breedte: int, diepte: int) -> FloorSizeSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return FloorSizeSerializer(
            data={"breedte": breedte, "diepte": diepte}, context={"request": request}
        )

    def test_gewone_zaal_is_geldig(self) -> None:
        self.assertTrue(self._serializer(1000, 900).is_valid())

    def test_vierkante_zaal_mag(self) -> None:
        self.assertTrue(self._serializer(1200, 1200).is_valid())

    def test_te_kleine_zaal_weigert(self) -> None:
        self.assertFalse(self._serializer(100, 900).is_valid())

    def test_te_grote_zaal_weigert(self) -> None:
        self.assertFalse(self._serializer(1000, 9000).is_valid())


@override_settings(ALLOWED_HOSTS=["*"])
class TableReleaseSerializerTests(MadeFlowTestCase):
    """Buitendeur voor het vrijgeven van een vastgelopen tafel."""

    def test_tafel_id_is_verplicht(self) -> None:
        s = TableReleaseSerializer(data={})

        self.assertFalse(s.is_valid())

    def test_geldig_tafel_id(self) -> None:
        s = TableReleaseSerializer(data={"table_id": 3})

        self.assertTrue(s.is_valid(), s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class TablePinStartSerializerTests(MadeFlowTestCase):
    """Buitendeur voor het starten van een pinterminal-betaling op een tafel."""

    def test_tafel_en_sleutel_zijn_verplicht(self) -> None:
        self.assertFalse(TablePinStartSerializer(data={"table_id": 1}).is_valid())

    def test_geldige_start(self) -> None:
        s = TablePinStartSerializer(data={"table_id": 1, "idempotency_key": str(uuid4())})

        self.assertTrue(s.is_valid(), s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class TafelCorrectieSerializerTests(MadeFlowTestCase):
    """Buitendeuren voor corrigeren en verhuizen."""

    def test_regels_wijzigen_vereist_minstens_een_regel(self) -> None:
        s = TableEditLinesSerializer(data={"table_id": 1, "lines": []})

        self.assertFalse(s.is_valid())

    def test_regels_wijzigen_met_een_regel(self) -> None:
        s = TableEditLinesSerializer(data={"table_id": 1, "lines": [{"line_id": 3, "quantity": 2}]})

        self.assertTrue(s.is_valid(), s.errors)

    def test_aantal_nul_weigert(self) -> None:
        """Een regel op nul zetten is hem verwijderen: dan laat je hem weg."""
        s = TableEditLinesSerializer(data={"table_id": 1, "lines": [{"line_id": 3, "quantity": 0}]})

        self.assertFalse(s.is_valid())

    def test_losse_regel_serializer(self) -> None:
        s = _TableLineEditSerializer(data={"line_id": 1, "quantity": 5})

        self.assertTrue(s.is_valid(), s.errors)

    def test_verhuizen_naar_dezelfde_tafel_weigert(self) -> None:
        s = TableMoveSerializer(data={"van_id": 4, "naar_id": 4})

        self.assertFalse(s.is_valid())

    def test_verhuizen_naar_een_andere_tafel(self) -> None:
        s = TableMoveSerializer(data={"van_id": 4, "naar_id": 5})

        self.assertTrue(s.is_valid(), s.errors)

    def test_samenvoegen_met_dezelfde_tafel_weigert(self) -> None:
        s = TableMergeSerializer(data={"van_id": 7, "naar_id": 7})

        self.assertFalse(s.is_valid())

    def test_samenvoegen_van_twee_tafels(self) -> None:
        s = TableMergeSerializer(data={"van_id": 7, "naar_id": 8})

        self.assertTrue(s.is_valid(), s.errors)

    def test_samenvoegen_zonder_doeltafel_weigert(self) -> None:
        s = TableMergeSerializer(data={"van_id": 7})

        self.assertFalse(s.is_valid())
        self.assertIn("naar_id", s.errors)

    def test_samenvoegen_met_een_onmogelijk_id_weigert(self) -> None:
        s = TableMergeSerializer(data={"van_id": -1, "naar_id": 8})

        self.assertFalse(s.is_valid())
        self.assertIn("van_id", s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class TafelBetaalSerializerTests(MadeFlowTestCase):
    """Buitendeuren voor splitsen, fooi en de bon."""

    def test_deelbetaling_van_nul_weigert(self) -> None:
        s = TableSplitPaySerializer(data={"table_id": 1, "method": "contant", "amount": "0.00"})

        self.assertFalse(s.is_valid())

    def test_deelbetaling_met_bedrag(self) -> None:
        s = TableSplitPaySerializer(data={"table_id": 1, "method": "contant", "amount": "7.50"})

        self.assertTrue(s.is_valid(), s.errors)

    def test_fooi_vereist_een_sleutel(self) -> None:
        s = TableTipSerializer(data={"table_id": 1, "amount": "2.00"})

        self.assertFalse(s.is_valid())

    def test_fooi_met_sleutel(self) -> None:
        s = TableTipSerializer(
            data={"table_id": 1, "amount": "2.00", "idempotency_key": str(uuid4())}
        )

        self.assertTrue(s.is_valid(), s.errors)

    def test_bon_zonder_adres_is_alleen_kijken(self) -> None:
        s = TableReceiptSerializer(data={"table_id": 1})

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["email"], "")

    def test_bon_met_onzinnig_adres_weigert(self) -> None:
        s = TableReceiptSerializer(data={"table_id": 1, "email": "geen adres"})

        self.assertFalse(s.is_valid())


class TafelBetalenSerializerTests(MadeFlowTestCase):
    """Buitendeur van QR en Bitcoin aan tafel: alleen de vorm, niet de grenzen."""

    def test_qr_start_met_een_tafel(self) -> None:
        s = TableQrStartSerializer(data={"table_id": 3})

        self.assertTrue(s.is_valid(), s.errors)

    def test_deelbedrag_is_optioneel_en_groter_dan_nul(self) -> None:
        self.assertNotIn("amount", self._geldig({"table_id": 3}))
        self.assertEqual(self._geldig({"table_id": 3, "amount": "2.50"})["amount"], Decimal("2.50"))
        self.assertFalse(TableQrStartSerializer(data={"table_id": 3, "amount": "0"}).is_valid())

    def test_alle_drie_de_startwegen_kennen_het_deelbedrag(self) -> None:
        for cls in (TablePinStartSerializer, TableQrStartSerializer, TableBitcoinStartSerializer):
            self.assertTrue(issubclass(cls, _DeelbedragSerializer))
            self.assertIn("amount", cls(data={"table_id": 1, "amount": "-1"}).fields)
        self.assertFalse(_DeelbedragSerializer(data={"amount": "-1"}).is_valid())

    def _geldig(self, data: dict[str, object]) -> dict[str, object]:
        s = TableQrStartSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        return dict(s.validated_data)

    def test_qr_start_zonder_tafel_weigert(self) -> None:
        s = TableQrStartSerializer(data={})

        self.assertFalse(s.is_valid())
        self.assertIn("table_id", s.errors)

    def test_bitcoin_start_met_een_onmogelijk_id_weigert(self) -> None:
        s = TableBitcoinStartSerializer(data={"table_id": 0})

        self.assertFalse(s.is_valid())

    def test_afbreken_vraagt_alleen_de_tafel(self) -> None:
        s = TablePaymentCancelSerializer(data={"table_id": 3})

        self.assertTrue(s.is_valid(), s.errors)


class TableCancelSerializerTests(MadeFlowTestCase):
    """Buitendeur van Tafel annuleren: een reden is verplicht."""

    def test_tafel_met_reden_is_geldig(self) -> None:
        s = TableCancelSerializer(
            data={
                "table_id": 3,
                "order_id": 7,
                "bedrag": "18.25",
                "reden": "  Anders aangeslagen  ",
            }
        )

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["reden"], "Anders aangeslagen")

    def test_zonder_reden_weigert(self) -> None:
        for data in (
            {"table_id": 3, "order_id": 7, "bedrag": "18.25"},
            {"table_id": 3, "order_id": 7, "bedrag": "18.25", "reden": ""},
            {"table_id": 3, "order_id": 7, "bedrag": "18.25", "reden": "   "},
        ):
            s = TableCancelSerializer(data=data)

            self.assertFalse(s.is_valid())
            self.assertIn("reden", s.errors)

    def test_te_lange_reden_weigert(self) -> None:
        s = TableCancelSerializer(
            data={"table_id": 3, "order_id": 7, "bedrag": "18.25", "reden": "x" * 501}
        )

        self.assertFalse(s.is_valid())

    def test_onmogelijk_tafel_id_weigert(self) -> None:
        s = TableCancelSerializer(
            data={"table_id": 0, "order_id": 7, "bedrag": "18.25", "reden": "Anders aangeslagen"}
        )

        self.assertFalse(s.is_valid())
        self.assertIn("table_id", s.errors)

    def test_zonder_bestelling_weigert(self) -> None:
        """Zonder order_id kan de service niet zien of de tafel intussen veranderd is."""
        s = TableCancelSerializer(
            data={"table_id": 3, "bedrag": "18.25", "reden": "Anders aangeslagen"}
        )

        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_zonder_bedrag_weigert(self) -> None:
        """Zonder bedrag kan de service niet zien of er intussen is bijbesteld."""
        s = TableCancelSerializer(
            data={"table_id": 3, "order_id": 7, "reden": "Anders aangeslagen"}
        )

        self.assertFalse(s.is_valid())
        self.assertIn("bedrag", s.errors)
