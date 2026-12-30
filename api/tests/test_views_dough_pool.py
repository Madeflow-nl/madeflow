"""Endpoint-tests voor pot-beheer.

Vier dingen die niet mogen: binnenkomen zonder inlog, binnenkomen met een te
lage rol, een pot van een andere bakkerij zien of bewerken, en data terugkrijgen
terwijl de vlag uit staat.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework.test import APIClient

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DoughPool, DoughPoolMember, DoughPoolOverride, Product
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition

WOENSDAG = date(2026, 4, 15)
LIJST = "/api/dough-pools/"


def _schema(kilos: str = "80.000") -> dict[str, object]:
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [4, 5]}
    return schema


class DoughPoolEndpointTests(MadeFlowTestCase):
    """De gewone gang van zaken: lijst, aanmaken, bijstellen, leden, dag-kilo's."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant)

    def test_aanmaken_en_teruglezen(self) -> None:
        resp = self.api.post(
            LIJST, data={"name": "Wit basisdeeg", "bake_schedule": _schema()}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["name"], "Wit basisdeeg")

        lijst = self.api.get(LIJST)
        self.assertEqual(len(lijst.data), 1)

    def test_ongeldig_schema_geeft_400(self) -> None:
        resp = self.api.post(
            LIJST, data={"name": "Wit", "bake_schedule": _schema("-5.000")}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(DoughPool.objects.filter(tenant=self.tenant).exists())

    def test_leden_zetten(self) -> None:
        pool = DoughPool.objects.create(name="Wit", tenant=self.tenant, bake_schedule=_schema())
        resp = self.api.post(
            f"{LIJST}{pool.pk}/members/",
            data={"members": [{"product_id": self.brood.pk, "manual_dough_grams": "913.92"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        lid = DoughPoolMember.objects.get(pool=pool)
        self.assertEqual(lid.product_id, self.brood.pk)
        self.assertEqual(lid.manual_dough_grams, Decimal("913.92"))

    def test_lid_uit_een_andere_pot_geeft_400(self) -> None:
        eerste = DoughPool.objects.create(name="Wit", tenant=self.tenant, bake_schedule=_schema())
        DoughPoolMember.objects.create(pool=eerste, product=self.brood, tenant=self.tenant)
        tweede = DoughPool.objects.create(
            name="Volkoren", tenant=self.tenant, bake_schedule=_schema()
        )
        resp = self.api.post(
            f"{LIJST}{tweede.pk}/members/",
            data={"members": [{"product_id": self.brood.pk}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_dag_kilos_zetten_en_wissen(self) -> None:
        pool = DoughPool.objects.create(name="Wit", tenant=self.tenant, bake_schedule=_schema())
        resp = self.api.post(
            f"{LIJST}{pool.pk}/day-kilos/",
            data={"date": WOENSDAG.isoformat(), "kilos": "40.000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(DoughPoolOverride.objects.filter(pool=pool, date=WOENSDAG).exists())

        self.api.post(
            f"{LIJST}{pool.pk}/day-kilos/", data={"date": WOENSDAG.isoformat()}, format="json"
        )
        self.assertFalse(DoughPoolOverride.objects.filter(pool=pool, date=WOENSDAG).exists())

    def test_verwijderen(self) -> None:
        pool = DoughPool.objects.create(name="Wit", tenant=self.tenant, bake_schedule=_schema())
        resp = self.api.delete(f"{LIJST}{pool.pk}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(DoughPool.objects.filter(pk=pool.pk).exists())

    def test_leden_voorstel_uit_het_basisdeeg(self) -> None:
        """Producten die hetzelfde basisdeeg delen worden voorgesteld, niet gezet."""
        basisdeeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        wrapper = Recipe.objects.create(name="Desembrood recept", tenant=self.tenant)
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=basisdeeg,
            role=ComponentRole.BASISDEEG,
        )
        self.brood.recipe = wrapper
        self.brood.save(update_fields=["recipe"])
        direct = Product.objects.create(name="Pistolet", tenant=self.tenant, recipe=basisdeeg)
        pool = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema(), recipe=basisdeeg
        )

        resp = self.api.get(f"{LIJST}{pool.pk}/suggested-members/")
        self.assertEqual(resp.status_code, 200)
        ids = {rij["product_id"] for rij in resp.data}
        self.assertEqual(ids, {self.brood.pk, direct.pk})
        self.assertFalse(DoughPoolMember.objects.filter(pool=pool).exists())

    def test_leden_voorstel_zonder_recept_is_leeg(self) -> None:
        pool = DoughPool.objects.create(name="Wit", tenant=self.tenant, bake_schedule=_schema())
        resp = self.api.get(f"{LIJST}{pool.pk}/suggested-members/")
        self.assertEqual(resp.data, [])


class DoughPoolFlagTests(MadeFlowTestCase):
    """Met de vlag uit bestaat de pot niet voor deze bakkerij."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.pool = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema()
        )

    def test_lijst_is_leeg(self) -> None:
        self.assertFalse(self.tenant.dough_pool_enabled)
        self.assertEqual(self.api.get(LIJST).data, [])

    def test_detail_geeft_404(self) -> None:
        self.assertEqual(self.api.get(f"{LIJST}{self.pool.pk}/").status_code, 404)

    def test_aanmaken_geeft_404(self) -> None:
        resp = self.api.post(
            LIJST, data={"name": "Nieuw", "bake_schedule": _schema()}, format="json"
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(DoughPool.objects.filter(tenant=self.tenant).count(), 1)


class DoughPoolPermissionTests(MadeFlowTestCase):
    """Zonder inlog of met een te lage rol komt er niemand binnen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])

    def test_zonder_inlog_geen_toegang(self) -> None:
        self.assertIn(APIClient().get(LIJST).status_code, (401, 403))

    def test_rol_onder_bakker_geeft_403(self) -> None:
        kassa = User.objects.create_user(username="kassa", password="testpass123")
        TenantStaff.objects.create(user=kassa, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        api = APIClient()
        api.force_authenticate(user=kassa)
        self.assertEqual(api.get(LIJST).status_code, 403)


class DoughPoolTenantTests(TwoTenantTestCase):
    """Een pot van bakkerij B is voor bakkerij A onzichtbaar en onbewerkbaar."""

    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.dough_pool_enabled = True
            tenant.save(update_fields=["dough_pool_enabled"])
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.andere_pool = DoughPool.objects.create(
            name="Wit", tenant=self.other_tenant, bake_schedule=_schema()
        )

    def test_pot_van_een_andere_bakkerij_staat_niet_in_de_lijst(self) -> None:
        self.assertEqual(self.api.get(LIJST).data, [])

    def test_pot_van_een_andere_bakkerij_geeft_404(self) -> None:
        self.assertEqual(self.api.get(f"{LIJST}{self.andere_pool.pk}/").status_code, 404)

    def test_pot_van_een_andere_bakkerij_is_niet_te_verwijderen(self) -> None:
        self.assertEqual(self.api.delete(f"{LIJST}{self.andere_pool.pk}/").status_code, 404)
        self.assertTrue(DoughPool.objects.filter(pk=self.andere_pool.pk).exists())
