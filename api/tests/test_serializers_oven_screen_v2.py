"""Outputcontract van manifest versie 2 en de querystring van de weekroute (ADR-0017)."""

from __future__ import annotations

from typing import Any

from django.test import SimpleTestCase

from api.serializers.oven_screen import (
    OvenScreenDayV2Serializer,
    OvenScreenManifestSerializer,
    OvenScreenManifestV2Serializer,
    OvenScreenProductV2Serializer,
    OvenScreenWeekQuerySerializer,
)


def _regel(**extra: Any) -> dict[str, Any]:
    return {"name": "Proefbrood", "total": 6, "ordered": 2, "stock": 4, **extra}


def _dag(dag: int, regels: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "production_date": f"2026-08-{dag}",
        "fulfilment_date": f"2026-08-{dag}",
        "status": "open",
        "total": sum(r["total"] for r in regels),
        "ordered": sum(r["ordered"] for r in regels),
        "stock": sum(r["stock"] for r in regels),
        "order_count": 0,
        "products": regels,
    }


def _manifest(versie: int, regel: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": versie,
        "manifest_id": "1b89f5c8-344c-4f83-b41c-8dcf39c32874",
        "tenant_slug": "proef",
        "generated_at": "2026-08-26T12:00:00Z",
        "timezone": "Europe/Amsterdam",
        "week_start": "2026-08-24",
        "week_end": "2026-08-31",
        "data_state": "current",
        "days": [_dag(27, [regel]), _dag(28, []), _dag(29, []), _dag(30, [])],
        "warnings": [],
    }


class OvenScreenV2SerializerTests(SimpleTestCase):
    def test_productregel_eist_een_geldig_product_id(self) -> None:
        self.assertTrue(OvenScreenProductV2Serializer(data=_regel(product_id=7)).is_valid())
        for fout in ({}, {"product_id": 0}, {"product_id": "x"}):
            with self.subTest(fout=fout):
                self.assertFalse(OvenScreenProductV2Serializer(data=_regel(**fout)).is_valid())

    def test_dag_gebruikt_de_v2_productregel(self) -> None:
        self.assertTrue(OvenScreenDayV2Serializer(data=_dag(27, [_regel(product_id=7)])).is_valid())
        self.assertFalse(OvenScreenDayV2Serializer(data=_dag(27, [_regel()])).is_valid())

    def test_manifest_v2_weigert_versie_1_en_omgekeerd(self) -> None:
        met_id, zonder_id = _regel(product_id=7), _regel()
        self.assertTrue(OvenScreenManifestV2Serializer(data=_manifest(2, met_id)).is_valid())
        self.assertFalse(OvenScreenManifestV2Serializer(data=_manifest(1, met_id)).is_valid())
        self.assertFalse(OvenScreenManifestV2Serializer(data=_manifest(2, zonder_id)).is_valid())
        self.assertFalse(OvenScreenManifestSerializer(data=_manifest(1, met_id)).is_valid())
        self.assertTrue(OvenScreenManifestSerializer(data=_manifest(1, zonder_id)).is_valid())

    def test_querystring_kent_alleen_versie_1_en_2(self) -> None:
        leeg = OvenScreenWeekQuerySerializer(data={})
        self.assertTrue(leeg.is_valid())
        self.assertEqual(leeg.validated_data["schema_version"], 1)
        twee = OvenScreenWeekQuerySerializer(data={"schema_version": "2"})
        self.assertTrue(twee.is_valid())
        self.assertEqual(twee.validated_data["schema_version"], 2)
        for fout in ("3", "0", "twee", ""):
            with self.subTest(fout=fout):
                self.assertFalse(
                    OvenScreenWeekQuerySerializer(data={"schema_version": fout}).is_valid()
                )
