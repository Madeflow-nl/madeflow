"""Contracttests voor het strikte V1 oven-screenmanifest.

Dekt StrictSerializer, LowercaseUUID4Field, RFC3339UTCSecondsField,
OvenScreenProductSerializer, OvenScreenDaySerializer en OvenScreenWarningSerializer genest.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.test import SimpleTestCase
from rest_framework import serializers

from api.serializers.oven_screen import OvenScreenManifestSerializer


def _product(name: str = "Desembrood") -> dict[str, Any]:
    return {"name": name, "total": 12, "ordered": 10, "stock": 2}


def _day(day: int, *, products: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = [_product()] if products is None else products
    return {
        "production_date": f"2026-08-{day:02d}",
        "fulfilment_date": f"2026-08-{day:02d}",
        "status": "open",
        "total": sum(row["total"] for row in rows),
        "ordered": sum(row["ordered"] for row in rows),
        "stock": sum(row["stock"] for row in rows),
        "order_count": 3 if rows else 0,
        "products": rows,
    }


def _warning(
    code: str = "work_outside_planning", *, day: int = 26, value: int = 0
) -> dict[str, Any]:
    return {
        "code": code,
        "production_date": f"2026-08-{day:02d}",
        "total": value,
        "ordered": value,
        "stock": 0,
        "order_count": value,
    }


def _manifest() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "manifest_id": "1b89f5c8-344c-4f83-b41c-8dcf39c32874",
        "tenant_slug": "bakkerij-demo",
        "generated_at": "2026-08-24T12:26:00Z",
        "timezone": "Europe/Amsterdam",
        "week_start": "2026-08-24",
        "week_end": "2026-08-31",
        "data_state": "current",
        "days": [_day(24), _day(25, products=[]), _day(27), _day(29)],
        "warnings": [],
    }


class OvenScreenManifestHappyPathTests(SimpleTestCase):
    def test_volledig_manifest_valideert_en_representeert_contracttypes(self) -> None:
        serializer = OvenScreenManifestSerializer(data=_manifest())

        self.assertTrue(serializer.is_valid(), serializer.errors)
        rendered = serializer.data
        self.assertEqual(rendered["schema_version"], 1)
        self.assertEqual(rendered["generated_at"], "2026-08-24T12:26:00Z")
        self.assertEqual(rendered["week_start"], "2026-08-24")
        self.assertEqual(rendered["days"][0]["products"][0]["name"], "Desembrood")

    def test_open_en_closed_zijn_de_enige_dagstatussen(self) -> None:
        payload = _manifest()
        payload["days"][1]["status"] = "closed"
        self.assertTrue(OvenScreenManifestSerializer(data=payload).is_valid())

        payload["days"][1]["status"] = "cancelled"
        self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_beide_warningcodes_valideren(self) -> None:
        for code in ("work_on_closed_day", "work_outside_planning"):
            with self.subTest(code=code):
                payload = _manifest()
                payload["warnings"] = [_warning(code)]
                self.assertTrue(OvenScreenManifestSerializer(data=payload).is_valid())


class OvenScreenManifestStrictShapeTests(SimpleTestCase):
    def test_onbekend_topniveauveld_faalt(self) -> None:
        payload = _manifest()
        payload["customer_name"] = "Verboden"

        serializer = OvenScreenManifestSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn("customer_name", serializer.errors)

    def test_onbekende_nested_velden_falen(self) -> None:
        cases: tuple[tuple[str, Callable[[dict[str, Any]], None]], ...] = (
            ("day", lambda value: value["days"][0].update({"order_id": 12})),
            ("product", lambda value: value["days"][0]["products"][0].update({"sku": "X"})),
            (
                "warning",
                lambda value: value.update(
                    {"warnings": [{**_warning("work_on_closed_day", day=25), "reason": "privé"}]}
                ),
            ),
        )

        for label, mutate in cases:
            with self.subTest(label=label):
                payload = _manifest()
                mutate(payload)
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_ontbrekend_veld_faalt(self) -> None:
        payload = _manifest()
        del payload["warnings"]

        serializer = OvenScreenManifestSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn("warnings", serializer.errors)

    def test_outputrepresentatie_weigert_stil_pii_filteren(self) -> None:
        payload = _manifest()
        payload["email"] = "niet-op-device@example.test"

        with self.assertRaises(serializers.ValidationError):
            _ = OvenScreenManifestSerializer(instance=payload).data


class OvenScreenManifestLimitTests(SimpleTestCase):
    def test_exact_vier_dagen_verplicht(self) -> None:
        for count in (3, 5):
            with self.subTest(count=count):
                payload = _manifest()
                payload["days"] = (payload["days"] * 2)[:count]
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_maximaal_128_productregels(self) -> None:
        payload = _manifest()
        payload["days"][0] = _day(24, products=[_product(f"Brood {i}") for i in range(128)])
        self.assertTrue(OvenScreenManifestSerializer(data=payload).is_valid())

        payload["days"][0] = _day(24, products=[_product(f"Brood {i}") for i in range(129)])
        self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_productnaam_grens_is_80_utf8_bytes(self) -> None:
        for name, expected in (("é" * 40, True), ("é" * 41, False), ("a" * 81, False), ("", False)):
            with self.subTest(byte_length=len(name.encode("utf-8"))):
                payload = _manifest()
                payload["days"][0] = _day(24, products=[_product(name)])
                self.assertEqual(OvenScreenManifestSerializer(data=payload).is_valid(), expected)

    def test_maximaal_zeven_waarschuwingen(self) -> None:
        payload = _manifest()
        payload["warnings"] = [_warning(day=day) for day in range(24, 31)]
        self.assertTrue(OvenScreenManifestSerializer(data=payload).is_valid())

        payload["warnings"].append(_warning(day=31))
        self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_tellingen_zijn_32bit_en_niet_negatief(self) -> None:
        for value, expected in (
            (0, True),
            (2_147_483_647, True),
            (-1, False),
            (2_147_483_648, False),
        ):
            with self.subTest(value=value):
                payload = _manifest()
                payload["warnings"] = [_warning(value=value)]
                self.assertEqual(OvenScreenManifestSerializer(data=payload).is_valid(), expected)


class OvenScreenManifestScalarTests(SimpleTestCase):
    def test_schema_timezone_en_datastate_zijn_exact(self) -> None:
        cases = (
            ("schema_version", 2),
            ("timezone", "UTC"),
            ("data_state", "stale"),
        )
        for field_name, value in cases:
            with self.subTest(field_name=field_name):
                payload = _manifest()
                payload[field_name] = value
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_generated_at_is_rfc3339_utc_op_hele_seconden(self) -> None:
        invalid_values = (
            "2026-08-24T12:26:00.000Z",
            "2026-08-24T14:26:00+02:00",
            "2026-08-24 12:26:00Z",
            "2026-08-24T12:26:00",
        )
        for value in invalid_values:
            with self.subTest(value=value):
                payload = _manifest()
                payload["generated_at"] = value
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_manifest_id_is_lowercase_uuid4(self) -> None:
        invalid_values = (
            "1B89F5C8-344C-4F83-B41C-8DCF39C32874",
            "1b89f5c8-344c-1f83-b41c-8dcf39c32874",
            "geen-uuid",
        )
        for value in invalid_values:
            with self.subTest(value=value):
                payload = _manifest()
                payload["manifest_id"] = value
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_tenant_slug_is_canoniek_ascii_en_maximaal_50(self) -> None:
        for value in ("Bakkerij", "bakkerij-é", "a" * 51, "bakkerij--demo"):
            with self.subTest(value=value):
                payload = _manifest()
                payload["tenant_slug"] = value
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())


class OvenScreenManifestInvariantTests(SimpleTestCase):
    def test_total_moet_ordered_plus_stock_zijn(self) -> None:
        payload = _manifest()
        payload["days"][0]["products"][0]["total"] = 99

        self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_productregels_sommen_exact_tot_dagtotalen(self) -> None:
        payload = _manifest()
        payload["days"][0]["total"] += 1
        payload["days"][0]["ordered"] += 1

        self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_productregel_met_nultotaal_faalt(self) -> None:
        payload = _manifest()
        payload["days"][0] = _day(
            24,
            products=[{"name": "Nulbrood", "total": 0, "ordered": 0, "stock": 0}],
        )

        self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_dagen_zijn_uniek_oplopend_en_binnen_week(self) -> None:
        for dates in ((25, 24, 27, 29), (24, 24, 27, 29), (23, 25, 27, 29)):
            with self.subTest(dates=dates):
                payload = _manifest()
                payload["days"] = [_day(day) for day in dates]
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_week_loopt_maandag_tot_volgende_maandag(self) -> None:
        payload = _manifest()
        payload["week_end"] = "2026-08-30"

        self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())

    def test_waarschuwingen_zijn_uniek_en_op_datum_code_gesorteerd(self) -> None:
        warning = _warning("work_on_closed_day", day=25)
        for warnings in (
            [warning, warning],
            [warning, _warning("work_on_closed_day", day=24)],
        ):
            with self.subTest(warnings=warnings):
                payload = _manifest()
                payload["warnings"] = warnings
                self.assertFalse(OvenScreenManifestSerializer(data=payload).is_valid())
