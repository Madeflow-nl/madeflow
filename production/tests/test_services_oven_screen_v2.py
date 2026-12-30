"""Weekmanifest versie 2: versie 1 met per productregel het product-id (ADR-0017)."""

from __future__ import annotations

from datetime import date

from api.serializers.oven_screen import (
    OvenScreenManifestSerializer,
    OvenScreenManifestV2Serializer,
)
from production.services.oven_screen import (
    OvenScreenPlanningUnavailable,
    build_oven_screen_manifest,
)
from production.tests.test_services_oven_screen import _OvenScreenTestBase

DONDERDAG = date(2026, 8, 27)  # de basis staat bevroren op woensdag 26 augustus 2026


class OvenScreenManifestV2Tests(_OvenScreenTestBase):
    def setUp(self) -> None:
        super().setUp()
        self._location([4, 5, 6, 7])
        self.brood = self._product("Proefbrood")
        self._stock(self.brood, DONDERDAG, 6)

    def _regels(self, manifest: dict[str, object]) -> list[dict[str, object]]:
        dagen = manifest["days"]
        assert isinstance(dagen, list)
        return [regel for dag in dagen for regel in dag["products"]]

    def test_versie_1_blijft_zonder_identifiers(self) -> None:
        manifest = build_oven_screen_manifest(tenant=self.tenant)
        self.assertEqual(manifest["schema_version"], 1)
        (regel,) = self._regels(dict(manifest))
        self.assertNotIn("product_id", regel)
        self.assertTrue(OvenScreenManifestSerializer(data=manifest).is_valid())

    def test_versie_2_draagt_het_product_id(self) -> None:
        manifest = build_oven_screen_manifest(tenant=self.tenant, schema_version=2)
        self.assertEqual(manifest["schema_version"], 2)
        (regel,) = self._regels(dict(manifest))
        self.assertEqual(
            (regel["product_id"], regel["name"], regel["total"]), (self.brood.pk, "Proefbrood", 6)
        )
        serializer = OvenScreenManifestV2Serializer(data=manifest)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_versie_2_kost_evenveel_queries_als_versie_1(self) -> None:
        with self.assertNumQueries(8):
            build_oven_screen_manifest(tenant=self.tenant, schema_version=2)

    def test_onbekende_versie_faalt_dicht(self) -> None:
        with self.assertRaises(OvenScreenPlanningUnavailable):
            build_oven_screen_manifest(tenant=self.tenant, schema_version=3)

    def test_product_van_andere_tenant_komt_niet_in_het_manifest(self) -> None:
        vreemd = self._product("Vreemd", tenant=self.other_tenant)
        self._stock(vreemd, DONDERDAG, 4)
        manifest = build_oven_screen_manifest(tenant=self.tenant, schema_version=2)
        ids = {regel["product_id"] for regel in self._regels(dict(manifest))}
        self.assertEqual(ids, {self.brood.pk})
