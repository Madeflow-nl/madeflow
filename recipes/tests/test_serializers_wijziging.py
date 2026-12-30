"""De gesloten lijst getypte wijzigingen (COMMIT_R9b1, ADR-0002): ``WijzigingenSerializer``."""

from __future__ import annotations

from typing import Any

from core.test_base import TwoTenantTestCase
from recipes.serializers import (
    ProefWijzigingenSerializer,
    ProefWijzigingenVoorbeeldSerializer,
    WijzigingenSerializer,
    WijzigingenVoorbeeldSerializer,
    WijzigingSerializer,
)
from recipes.serializers.wijziging import MAX_WIJZIGINGEN


def _w(
    veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any
) -> dict[str, Any]:
    return {"veld": veld, "sleutel": sleutel, "waarde": waarde, "eenheid": eenheid, **extra}


class WijzigingSerializerTests(TwoTenantTestCase):
    def _geldig(self, *wijzigingen: dict[str, Any], **body: Any) -> bool:
        return bool(
            WijzigingenSerializer(data={"wijzigingen": list(wijzigingen), **body}).is_valid()
        )

    def test_gesloten_lijst_velden_en_eenheden(self) -> None:
        self.assertTrue(
            self._geldig(_w("regel", 12, "250", "g"), _w("regel", "nieuw-1", "2", "pct"))
        )
        self.assertTrue(self._geldig(_w("batch", "", "1.5", "kg"), _w("aantal", "", 12)))
        self.assertTrue(
            self._geldig(_w("productieverlies", "", None, "pct"), _w("per_batch", "", 1))
        )
        self.assertTrue(self._geldig(_w("nieuwe_regel", "nieuw-1", "9", "g", ingredient=4)))
        self.assertTrue(self._geldig())
        for fout in (
            _w("naam", 12, "1", "g"),  # onbekend veld
            _w("regel", 12, "1", "ml"),  # onbekende eenheid
            _w("batch", "", "1", "pct"),  # eenheid past niet bij het veld
            _w("regel", "water", "1", "g"),  # sleutel is geen regel-id
            _w("koppel", "nieuw-1", "1", "g"),  # een koppel heeft geen tijdelijke sleutel
            _w("aantal", 4, 3),  # sleutel waar geen hoort
            _w("regel", 12, None, "g"),  # waarde ontbreekt
            _w("regel", 12, "-1", "g"),  # negatief
            _w("regel", 12, "1e12", "g"),  # absurd groot
            _w("regel", 12, "veel", "g"),  # geen getal
            _w("aantal", "", "2.5"),  # geen heel getal
            _w("per_batch", "", 3),
            _w("nieuwe_regel", "nieuw-1", "9", "g"),  # zonder ingrediënt
            _w("regel", 12, "9", "g", ingredient=4),  # ingrediënt bij een bestaande regel
            {**_w("regel", 12, "9", "g"), "extra": 1},  # onbekende sleutel in een wijziging
        ):
            with self.subTest(fout=fout):
                self.assertFalse(self._geldig(fout))

    def test_niet_samen_met_de_oude_invoer_en_begrensd(self) -> None:
        self.assertFalse(self._geldig(_w("aantal", "", 2), structuur={"name": "x"}))
        self.assertFalse(self._geldig(_w("aantal", "", 2), versie=3))
        teveel = [_w("aantal", "", 2)] * (MAX_WIJZIGINGEN + 1)
        self.assertFalse(self._geldig(*teveel))

    def test_keer_deelt_een_gewicht_door_n(self) -> None:
        """Besluit 9 dec: getypt bij N keer het recept gaat als één keer het recept het recept in."""
        from decimal import Decimal

        s = WijzigingSerializer(data=_w("regel", 12, "4000", "g", keer=10))
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["waarde"], Decimal("400"))
        self.assertNotIn("keer", s.validated_data)
        s = WijzigingSerializer(data=_w("koppel", 7, "1", "kg", keer=37))
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["waarde"], Decimal(1) / 37)
        s = WijzigingSerializer(data=_w("regel", 12, "2", "pct", keer=1))
        self.assertTrue(s.is_valid(), s.errors)
        for fout in (
            _w("regel", 12, "2", "pct", keer=10),  # een percentage hangt niet aan N
            _w("batch", "", "1500", "g", keer=2),
            _w("aantal", "", 3, keer=2),
            _w("regel", 12, "400", "g", keer=0),
            _w("regel", 12, "400", "g", keer=10000),
        ):
            with self.subTest(fout=fout):
                self.assertFalse(WijzigingSerializer(data=fout).is_valid())

    def test_een_wijziging_los_en_sleutel_als_getal(self) -> None:
        serializer = WijzigingSerializer(data=_w("regel", 12, "250", "kg"))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["sleutel"], "12")


class ProefWijzigingSerializerTests(TwoTenantTestCase):
    """R9c: regel van een subrecept, subrecept weg, een regel die alleen in de proef bestaat, en
    de body van proef opslaan en het voorbeeld van een proef."""

    def _geldig(self, *wijzigingen: dict[str, Any]) -> bool:
        return bool(WijzigingenSerializer(data={"wijzigingen": list(wijzigingen)}).is_valid())

    def test_kindregel_vraagt_een_subrecept_en_alleen_daar(self) -> None:
        self.assertTrue(self._geldig(_w("kindregel", 12, "40", "g", kind=7)))
        self.assertFalse(self._geldig(_w("kindregel", 12, "40", "g")))
        self.assertFalse(self._geldig(_w("regel", 12, "40", "g", kind=7)))
        # Sinds O3a: ook een regel die eerder in de lijst in het subrecept is toegevoegd.
        self.assertTrue(self._geldig(_w("kindregel", "nieuw-1", "40", "g", kind=7)))
        # Koude blik 69e148947, H1: ook een regel die alleen in de kindproef bestaat (de service
        # vertaalt of weigert hem), en weekwater/volgorde op die sleutels.
        self.assertTrue(self._geldig(_w("kindregel", "-1", "40", "g", kind=7)))
        self.assertTrue(self._geldig(_w("weekwater", "nieuw-1", 1, kind=7)))
        self.assertTrue(self._geldig(_w("volgorde", "-3", 0, kind=7)))
        self.assertFalse(self._geldig(_w("kindregel", "-0", "40", "g", kind=7)))
        self.assertFalse(self._geldig(_w("weekwater", "x-1", 1, kind=7)))

    def test_subrecept_weg_en_proefregel(self) -> None:
        self.assertTrue(self._geldig(_w("verwijder_koppel", 5)))
        # H1: een koppel dat alleen in de proef bestaat (min het subrecept-id).
        self.assertTrue(self._geldig(_w("verwijder_koppel", "-1")))
        self.assertTrue(self._geldig(_w("koppel", "-1499", "40", "g")))
        self.assertFalse(self._geldig(_w("verwijder_koppel", "-0")))
        self.assertFalse(self._geldig(_w("verwijder_koppel", 5, "1", "g")))
        self.assertTrue(self._geldig(_w("regel", "-2", "40", "g")))
        self.assertTrue(self._geldig(_w("verwijder_regel", "-2")))
        self.assertFalse(self._geldig(_w("koppel", "nieuw-2", "40", "g")))
        self.assertFalse(self._geldig(_w("regel", "-0", "40", "g")))

    def test_proef_opslaan_body_gesloten(self) -> None:
        nu = "2026-12-09T10:00:00Z"
        goed = {"wijzigingen": [_w("aantal", "", 3)], "geladen_bijgewerkt": nu}
        s = ProefWijzigingenSerializer(data=goed | {"subrecept_keuzes": {"4": "eigen"}})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["subrecept_keuzes"], {4: "eigen"})
        self.assertEqual(s.validated_data["producten"], [])
        self.assertFalse(ProefWijzigingenSerializer(data={"wijzigingen": []}).is_valid())
        extras: tuple[dict[str, Any], ...] = ({"structuur": {}}, {"productie": {}}, {"versie": 1})
        for extra in extras:
            with self.subTest(extra=extra):
                self.assertFalse(ProefWijzigingenSerializer(data=goed | extra).is_valid())
        fout = goed | {"subrecept_keuzes": {"x": "alle"}}
        self.assertFalse(ProefWijzigingenSerializer(data=fout).is_valid())

    def test_proef_voorbeeld_body_gesloten(self) -> None:
        goed = {"versie": 3, "wijzigingen": [_w("aantal", "", 3)]}
        self.assertTrue(ProefWijzigingenVoorbeeldSerializer(data=goed).is_valid())
        self.assertFalse(ProefWijzigingenVoorbeeldSerializer(data={"versie": 3}).is_valid())
        extras: tuple[dict[str, Any], ...] = (
            {"structuur": {}},
            {"loaded_updated_at": "2026-12-09T10:00:00Z"},
        )
        for extra in extras:
            with self.subTest(extra=extra):
                self.assertFalse(ProefWijzigingenVoorbeeldSerializer(data=goed | extra).is_valid())
        self.assertFalse(
            ProefWijzigingenVoorbeeldSerializer(
                data=goed | {"producten": [{"product_id": "x"}]}
            ).is_valid()
        )

    def test_nieuw_koppel_vraagt_een_subrecept_en_een_tijdelijke_sleutel(self) -> None:
        self.assertTrue(self._geldig(_w("nieuw_koppel", "nieuw-1", "300", "g", kind=7)))
        self.assertFalse(self._geldig(_w("nieuw_koppel", "nieuw-1", "300", "g")))
        self.assertFalse(self._geldig(_w("nieuw_koppel", 12, "300", "g", kind=7)))
        self.assertFalse(self._geldig(_w("nieuw_koppel", "nieuw-1", None, "g", kind=7)))
        self.assertFalse(self._geldig(_w("koppel", 12, "300", "g", kind=7)))

    def test_voorbeeld_op_live_met_producten_gesloten(self) -> None:
        goed = {"wijzigingen": [], "producten": [{"product_id": 3, "weight_grams": 700}]}
        s = WijzigingenVoorbeeldSerializer(data=goed)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertTrue(WijzigingenVoorbeeldSerializer(data={"wijzigingen": []}).is_valid())
        extras: tuple[dict[str, Any], ...] = ({"structuur": {}}, {"versie": 1}, {"x": 1})
        for extra in extras:
            with self.subTest(extra=extra):
                self.assertFalse(WijzigingenVoorbeeldSerializer(data=goed | extra).is_valid())
