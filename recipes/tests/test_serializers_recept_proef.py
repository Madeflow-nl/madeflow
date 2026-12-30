"""Tests voor de proef-serializers (ADR-0023, COMMIT_B4)."""

from __future__ import annotations

from django.test import SimpleTestCase

from recipes.serializers import InGebruikSerializer, ProefMakenSerializer, ProefOpslaanSerializer
from recipes.serializers.recept_proef import (
    ProefProductSerializer,
    ProefStructuurSerializer,
    ProefVoorbeeldSerializer,
    VersieQuerySerializer,
)

_STRUCTUUR = {"name": "Brood", "ingredients": [{"ingredient_name": "Bloem", "percentage": "100"}]}


class ProefSerializerTests(SimpleTestCase):
    def test_maken_vraagt_een_naam_van_hooguit_80_tekens(self) -> None:
        self.assertTrue(ProefMakenSerializer(data={"naam": "meer water"}).is_valid())
        self.assertFalse(ProefMakenSerializer(data={}).is_valid())
        self.assertFalse(ProefMakenSerializer(data={"naam": "x" * 81}).is_valid())

    def test_opslaan_zonder_stale_guard_van_het_live_recept(self) -> None:
        s = ProefOpslaanSerializer(
            data={"structuur": _STRUCTUUR, "geladen_bijgewerkt": "2026-11-26T10:00:00Z"}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("loaded_updated_at", s.validated_data["structuur"])

    def test_opslaan_vraagt_geladen_bijgewerkt_en_regels(self) -> None:
        self.assertFalse(ProefOpslaanSerializer(data={"structuur": _STRUCTUUR}).is_valid())
        leeg = {"name": "Brood"}
        self.assertFalse(
            ProefOpslaanSerializer(
                data={"structuur": leeg, "geladen_bijgewerkt": "2026-11-26T10:00:00Z"}
            ).is_valid()
        )

    def test_proefstructuur_heeft_geen_loaded_updated_at_nodig(self) -> None:
        s = ProefStructuurSerializer(data=_STRUCTUUR)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("loaded_updated_at", ProefStructuurSerializer().fields)

    def test_in_gebruik_vraagt_de_geziene_stand_en_een_optionele_datum(self) -> None:
        gezien = {"geladen_bijgewerkt": "2026-11-26T10:00:00Z"}
        self.assertTrue(InGebruikSerializer(data=gezien).is_valid())
        self.assertTrue(
            InGebruikSerializer(data=gezien | {"ingangsdatum": "2026-12-01"}).is_valid()
        )
        self.assertFalse(InGebruikSerializer(data=gezien | {"ingangsdatum": "morgen"}).is_valid())
        self.assertFalse(InGebruikSerializer(data={}).is_valid())

    def test_subrecept_keuzes_als_getal_met_alle_of_eigen(self) -> None:
        basis = {"structuur": _STRUCTUUR, "geladen_bijgewerkt": "2026-11-26T10:00:00Z"}
        s = ProefOpslaanSerializer(data=basis | {"subrecept_keuzes": {"7": "eigen"}})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["subrecept_keuzes"], {7: "eigen"})
        self.assertFalse(
            ProefOpslaanSerializer(data=basis | {"subrecept_keuzes": {"7": "half"}}).is_valid()
        )
        self.assertFalse(
            ProefOpslaanSerializer(data=basis | {"subrecept_keuzes": {"x": "alle"}}).is_valid()
        )

    def test_versie_query_is_een_positief_getal_of_afwezig(self) -> None:
        self.assertTrue(VersieQuerySerializer(data={}).is_valid())
        s = VersieQuerySerializer(data={"versie": "12"})
        self.assertTrue(s.is_valid())
        self.assertEqual(s.validated_data["versie"], 12)
        for fout in ("abc", "0", "-3"):
            self.assertFalse(VersieQuerySerializer(data={"versie": fout}).is_valid(), fout)

    def test_proef_voorbeeld_vraagt_versie_en_structuur_zonder_geziene_stand(self) -> None:
        s = ProefVoorbeeldSerializer(data={"versie": 7, "structuur": _STRUCTUUR})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["versie"], 7)
        self.assertTrue(
            ProefVoorbeeldSerializer(
                data={"versie": 7, "structuur": _STRUCTUUR, "productie": {"batch_g": "7000"}}
            ).is_valid()
        )
        self.assertFalse(ProefVoorbeeldSerializer(data={"structuur": _STRUCTUUR}).is_valid())
        nul = {"versie": 0, "structuur": _STRUCTUUR}
        self.assertFalse(ProefVoorbeeldSerializer(data=nul).is_valid())
        self.assertFalse(ProefVoorbeeldSerializer(data={"versie": 7}).is_valid())


class ProefProductenSerializerTests(SimpleTestCase):
    """Stuks per batch en gewicht per stuk in een proef (PLAN_RECEPT_STUK_OF_BATCH, B+C)."""

    def _opslaan(self, producten: object) -> ProefOpslaanSerializer:
        return ProefOpslaanSerializer(
            data={
                "structuur": _STRUCTUUR,
                "geladen_bijgewerkt": "2026-12-06T10:00:00Z",
                "producten": producten,
            }
        )

    def test_alleen_de_getypte_velden_komen_mee(self) -> None:
        s = self._opslaan(
            [{"product_id": 3, "stuks_per_batch": None}, {"product_id": 4, "weight_grams": 80}]
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(
            [dict(p) for p in s.validated_data["producten"]],
            [{"product_id": 3, "stuks_per_batch": None}, {"product_id": 4, "weight_grams": 80}],
        )

    def test_geen_nul_of_negatief(self) -> None:
        self.assertFalse(self._opslaan([{"product_id": 3, "stuks_per_batch": 0}]).is_valid())
        self.assertFalse(self._opslaan([{"product_id": 3, "weight_grams": 0}]).is_valid())
        self.assertFalse(self._opslaan([{"weight_grams": 80}]).is_valid())

    def test_product_serializer_los(self) -> None:
        s = ProefProductSerializer(data={"product_id": 3})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(dict(s.validated_data), {"product_id": 3})
        self.assertFalse(
            ProefProductSerializer(data={"product_id": 3, "weight_grams": 100001}).is_valid()
        )

    def test_voorbeeld_kent_ze_ook(self) -> None:
        s = ProefVoorbeeldSerializer(
            data={
                "versie": 1,
                "structuur": _STRUCTUUR,
                "producten": [{"product_id": 3, "weight_grams": 80}],
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["producten"][0]["weight_grams"], 80)
