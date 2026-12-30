"""Schrijfpad-tests voor pot-beheer: logboek, vangnet en de tenant-grens.

Elke echte wijziging aan een pot moet in het logboek landen: de kilo's zijn de
knop die de verkoop open- en dichtzet, dus moet te achterhalen zijn wie hem
wanneer heeft omgezet. En het vangnet uit ADR-0002: wie de serializer overslaat,
komt er alsnog niet langs met een ongeldig schema.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DoughPool, DoughPoolMember, DoughPoolOverride, Product
from products.services.dough_pool_admin import (
    delete_pool,
    log_pool_change,
    save_pool,
    set_day_kilos,
    set_members,
)

WOENSDAG = date(2026, 4, 15)


def _schema(kilos: str = "80.000", serves: list[int] | None = None) -> dict[str, object]:
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": serves or [4, 5]}
    return schema


class DoughPoolAdminServiceTests(MadeFlowTestCase):
    """Het schrijfpad: vangnet achter de buitendeur, plus het logboek."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant)
        self.pistolet = Product.objects.create(name="Pistolet", tenant=self.tenant)

    def _logregels(self, action: str) -> list[ActivityLog]:
        return list(ActivityLog.objects.filter(tenant=self.tenant, action=action))

    def test_logregel_hangt_altijd_aan_de_pot(self) -> None:
        """Ook een wijziging aan een lid wijst naar de pot; daar zit de knop."""
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        log_pool_change(self.tenant, self.user, "dough_pool_updated", pool, {"test": 1}, None)
        regel = self._logregels("dough_pool_updated")[0]
        self.assertEqual(regel.target_type, "dough_pool")
        self.assertEqual(regel.target_id, pool.pk)
        self.assertEqual(regel.target_label, "Wit")

    def test_aanmaken_schrijft_een_logregel(self) -> None:
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        regels = self._logregels("dough_pool_created")
        self.assertEqual(len(regels), 1)
        self.assertEqual(regels[0].target_id, pool.pk)

    def test_kilos_wijzigen_logt_oud_en_nieuw(self) -> None:
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema("80.000"))
        save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema("40.000"), pool=pool)
        regels = self._logregels("dough_pool_updated")
        self.assertEqual(len(regels), 1)
        wijziging = regels[0].changes["bake_schedule"]
        self.assertEqual(wijziging["old"]["3"]["kilos"], "80.000")
        self.assertEqual(wijziging["new"]["3"]["kilos"], "40.000")

    def test_niets_wijzigen_logt_niets(self) -> None:
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema(), pool=pool)
        self.assertEqual(self._logregels("dough_pool_updated"), [])

    def test_verwijderen_logt_de_leden_mee(self) -> None:
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        set_members(self.tenant, self.user, pool, [self.brood])
        delete_pool(self.tenant, self.user, pool)
        regels = self._logregels("dough_pool_deleted")
        self.assertEqual(regels[0].changes["leden"], ["Desembrood"])
        self.assertFalse(DoughPool.objects.filter(pk=pool.pk).exists())

    def test_ongeldig_schema_komt_er_ook_zonder_serializer_niet_langs(self) -> None:
        """Het vangnet uit ADR-0002: een shell-sessie is geen vrijbrief."""
        with self.assertRaises(DjangoValidationError):
            save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema("-5.000"))

    def test_leden_zetten_en_weghalen(self) -> None:
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        set_members(self.tenant, self.user, pool, [self.brood, self.pistolet])
        self.assertEqual(DoughPoolMember.objects.filter(pool=pool).count(), 2)
        set_members(self.tenant, self.user, pool, [self.brood])
        self.assertEqual(DoughPoolMember.objects.filter(pool=pool).count(), 1)
        self.assertEqual(len(self._logregels("dough_pool_members_updated")), 2)

    def test_product_uit_een_andere_pot_wordt_geweigerd(self) -> None:
        """Een product hoort bij hoogstens een pot; anders telt zijn deeg dubbel."""
        eerste = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        set_members(self.tenant, self.user, eerste, [self.brood])
        tweede = save_pool(self.tenant, self.user, name="Volkoren", bake_schedule=_schema())
        with self.assertRaises(DjangoValidationError):
            set_members(self.tenant, self.user, tweede, [self.brood])

    def test_dag_uitzondering_zetten_en_wissen(self) -> None:
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        set_day_kilos(self.tenant, self.user, pool, WOENSDAG, Decimal("40.000"))
        self.assertTrue(DoughPoolOverride.objects.filter(pool=pool, date=WOENSDAG).exists())
        set_day_kilos(self.tenant, self.user, pool, WOENSDAG, None)
        self.assertFalse(DoughPoolOverride.objects.filter(pool=pool, date=WOENSDAG).exists())
        self.assertEqual(len(self._logregels("dough_pool_kilos_updated")), 2)

    def test_negatieve_dag_kilos_worden_geweigerd(self) -> None:
        pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        with self.assertRaises(DjangoValidationError):
            set_day_kilos(self.tenant, self.user, pool, WOENSDAG, Decimal("-1.000"))


class DoughPoolAdminTenantTests(TwoTenantTestCase):
    """Een pot van bakkerij A is niet bewerkbaar vanuit bakkerij B."""

    def test_pot_van_een_andere_bakkerij_is_niet_bewerkbaar(self) -> None:
        pool = save_pool(self.other_tenant, None, name="Wit", bake_schedule=_schema())
        with self.assertRaises(DjangoValidationError):
            save_pool(self.tenant, self.user, name="Gekaapt", bake_schedule=_schema(), pool=pool)
        pool.refresh_from_db()
        self.assertEqual(pool.name, "Wit")

    def test_leden_van_een_andere_bakkerij_zijn_niet_te_zetten(self) -> None:
        pool = save_pool(self.other_tenant, None, name="Wit", bake_schedule=_schema())
        product = Product.objects.create(name="Desembrood", tenant=self.tenant)
        with self.assertRaises(DjangoValidationError):
            set_members(self.tenant, self.user, pool, [product])


class DoughPoolHardeningTests(MadeFlowTestCase):
    """Drie gaten die de koude blik vlak voor de merge vond."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant)

    def test_recept_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        """Elk ander veld had zijn grens al; deze FK kwam als kaal getal binnen."""
        from core.models import Tenant
        from recipes.models import Recipe

        ander = Tenant.objects.create(name="Andere bakker", slug="ander")
        vreemd = Recipe.objects.create(name="Wit deeg", tenant=ander)
        with self.assertRaises(DjangoValidationError):
            save_pool(
                self.tenant,
                self.user,
                name="Wit",
                bake_schedule=_schema(),
                recipe_id=vreemd.pk,
                pool=self.pool,
            )

    def test_eigen_recept_mag_gewoon(self) -> None:
        from recipes.models import Recipe

        eigen = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        save_pool(
            self.tenant,
            self.user,
            name="Wit",
            bake_schedule=_schema(),
            recipe_id=eigen.pk,
            pool=self.pool,
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.recipe_id, eigen.pk)

    def test_handmatig_gewicht_op_een_variant_landt_op_de_root(self) -> None:
        """Anders verdwijnt het gewicht stil en valt het lid terug op de berekening."""
        variant = Product.objects.create(
            name="Desembrood groot", tenant=self.tenant, parent=self.brood
        )
        set_members(
            self.tenant,
            self.user,
            self.pool,
            [variant],
            manual_grams={variant.pk: Decimal("913.92")},
        )
        lid = DoughPoolMember.objects.get(pool=self.pool)
        self.assertEqual(lid.product_id, self.brood.pk)
        self.assertEqual(lid.manual_dough_grams, Decimal("913.92"))

    def test_twee_varianten_van_hetzelfde_product_worden_geweigerd(self) -> None:
        """Ze landen op dezelfde root; welk gewicht zou dan winnen?"""
        een = Product.objects.create(name="Groot", tenant=self.tenant, parent=self.brood)
        twee = Product.objects.create(name="Klein", tenant=self.tenant, parent=self.brood)
        with self.assertRaises(DjangoValidationError):
            set_members(self.tenant, self.user, self.pool, [een, twee])


class RecipeOngewijzigdTests(MadeFlowTestCase):
    """Een veld dat de caller niet noemt, blijft zoals het is.

    Het scherm stuurt bij "weekschema opslaan" alleen naam, schema en de
    actief-vlag mee. Zonder dit onderscheid wiste elke opslag stilletjes de
    recept-koppeling, en daarmee het hele leden-voorstel.
    """

    def setUp(self) -> None:
        super().setUp()
        from recipes.models import Recipe

        self.deeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        self.pool = save_pool(
            self.tenant,
            self.user,
            name="Wit",
            bake_schedule=_schema(),
            recipe_id=self.deeg.pk,
        )

    def test_opslaan_zonder_recept_laat_het_recept_staan(self) -> None:
        save_pool(
            self.tenant,
            self.user,
            name="Wit",
            bake_schedule=_schema("40.000"),
            pool=self.pool,
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.recipe_id, self.deeg.pk)

    def test_expliciet_leeg_wist_het_recept_wel(self) -> None:
        """Losmaken moet kunnen; alleen het stilzwijgend wissen was fout."""
        save_pool(
            self.tenant,
            self.user,
            name="Wit",
            bake_schedule=_schema(),
            recipe_id=None,
            pool=self.pool,
        )
        self.pool.refresh_from_db()
        self.assertIsNone(self.pool.recipe_id)


class LedenBehoudenTests(MadeFlowTestCase):
    """Een opslag over het ene product mag het andere niet stilletjes slopen."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = save_pool(self.tenant, self.user, name="Wit", bake_schedule=_schema())
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant, is_active=True)
        self.stol = Product.objects.create(name="Kerststol", tenant=self.tenant, is_active=False)

    def test_handmatig_gewicht_blijft_staan_als_het_niet_meekomt(self) -> None:
        """Anders valt dat lid als onweegbaar uit de pot, zonder logregel."""
        set_members(
            self.tenant,
            self.user,
            self.pool,
            [self.brood],
            manual_grams={self.brood.pk: Decimal("913.92")},
        )
        set_members(self.tenant, self.user, self.pool, [self.brood, self.stol])
        lid = DoughPoolMember.objects.get(pool=self.pool, product=self.brood)
        self.assertEqual(lid.manual_dough_grams, Decimal("913.92"))

    def test_een_gewicht_is_nog_steeds_te_wijzigen(self) -> None:
        set_members(
            self.tenant,
            self.user,
            self.pool,
            [self.brood],
            manual_grams={self.brood.pk: Decimal("913.92")},
        )
        set_members(
            self.tenant,
            self.user,
            self.pool,
            [self.brood],
            manual_grams={self.brood.pk: Decimal("800.00")},
        )
        lid = DoughPoolMember.objects.get(pool=self.pool, product=self.brood)
        self.assertEqual(lid.manual_dough_grams, Decimal("800.00"))
