"""Het leden-voorstel uit de basisdeeg-koppelingen.

Een voorstel, geen inrichting: het schrijft niets. Wat het wel moet doen is de
producten vinden die volgens de recepten uit hetzelfde deeg komen, en producten
overslaan die al in een andere pot zitten.
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DoughPool, DoughPoolMember, Product
from products.services.dough_pool_suggest import beschikbare_degen, suggested_members
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition


def _schema() -> dict[str, object]:
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": "80.000", "serves": [4, 5]}
    return schema


class SuggestedMembersTests(MadeFlowTestCase):
    """Direct het deeg, of via een basisdeeg-koppeling: allebei tellen ze."""

    def setUp(self) -> None:
        super().setUp()
        self.basisdeeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        self.pool = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema(), recipe=self.basisdeeg
        )

    def _product_met_wrapper(self, naam: str) -> Product:
        wrapper = Recipe.objects.create(name=f"{naam} recept", tenant=self.tenant)
        RecipeComposition.objects.create(
            parent_recipe=wrapper, child_recipe=self.basisdeeg, role=ComponentRole.BASISDEEG
        )
        return Product.objects.create(name=naam, tenant=self.tenant, recipe=wrapper)

    def test_product_dat_het_deeg_direct_gebruikt(self) -> None:
        product = Product.objects.create(name="Pistolet", tenant=self.tenant, recipe=self.basisdeeg)
        self.assertEqual(list(suggested_members(self.pool, self.tenant)), [product])

    def test_product_via_een_basisdeeg_koppeling(self) -> None:
        product = self._product_met_wrapper("Desembrood")
        self.assertEqual(list(suggested_members(self.pool, self.tenant)), [product])

    def test_product_met_een_ander_deeg_valt_af(self) -> None:
        ander = Recipe.objects.create(name="Volkoren deeg", tenant=self.tenant)
        Product.objects.create(name="Volkoren", tenant=self.tenant, recipe=ander)
        self.assertEqual(list(suggested_members(self.pool, self.tenant)), [])

    def test_pot_zonder_recept_stelt_niets_voor(self) -> None:
        """Geen koppeling betekent met de hand kiezen, niet een lege pot."""
        kaal = DoughPool.objects.create(name="Kaal", tenant=self.tenant, bake_schedule=_schema())
        Product.objects.create(name="Pistolet", tenant=self.tenant, recipe=self.basisdeeg)
        self.assertEqual(list(suggested_members(kaal, self.tenant)), [])

    def test_product_uit_een_andere_pot_valt_af(self) -> None:
        """Een product hoort bij hoogstens een pot; anders telt zijn deeg dubbel."""
        product = Product.objects.create(name="Pistolet", tenant=self.tenant, recipe=self.basisdeeg)
        andere = DoughPool.objects.create(
            name="Volkoren", tenant=self.tenant, bake_schedule=_schema()
        )
        DoughPoolMember.objects.create(pool=andere, product=product, tenant=self.tenant)
        self.assertEqual(list(suggested_members(self.pool, self.tenant)), [])

    def test_eigen_leden_blijven_in_het_voorstel_staan(self) -> None:
        """Het voorstel toont de huidige inrichting, het verbergt hem niet."""
        product = Product.objects.create(name="Pistolet", tenant=self.tenant, recipe=self.basisdeeg)
        DoughPoolMember.objects.create(pool=self.pool, product=product, tenant=self.tenant)
        self.assertEqual(list(suggested_members(self.pool, self.tenant)), [product])

    def test_inactief_product_valt_af(self) -> None:
        Product.objects.create(
            name="Pistolet", tenant=self.tenant, recipe=self.basisdeeg, is_active=False
        )
        self.assertEqual(list(suggested_members(self.pool, self.tenant)), [])


class SuggestedMembersTenantTests(TwoTenantTestCase):
    """Het voorstel kijkt nooit over de bakkerij-grens."""

    def test_producten_van_een_andere_bakkerij_vallen_af(self) -> None:
        deeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        pool = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema(), recipe=deeg
        )
        Product.objects.create(name="Pistolet", tenant=self.other_tenant, recipe=deeg)
        self.assertEqual(list(suggested_members(pool, self.tenant)), [])


class BeschikbareDegenTests(MadeFlowTestCase):
    """De degen van een bakkerij: recepten waar andere recepten naar wijzen.

    Er bestaat geen vlag "dit is een basisdeeg"; het volgt uit de koppelingen,
    net als bij het bereidingsoverzicht.
    """

    def test_een_recept_dat_als_basisdeeg_gebruikt_wordt_telt_mee(self) -> None:
        deeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        wrapper = Recipe.objects.create(name="Desembrood recept", tenant=self.tenant)
        RecipeComposition.objects.create(
            parent_recipe=wrapper, child_recipe=deeg, role=ComponentRole.BASISDEEG
        )
        self.assertEqual(beschikbare_degen(self.tenant), [(deeg.pk, "Wit deeg")])

    def test_een_los_recept_is_geen_deeg(self) -> None:
        Recipe.objects.create(name="Appeltaart", tenant=self.tenant)
        self.assertEqual(beschikbare_degen(self.tenant), [])

    def test_elk_deeg_staat_er_een_keer_in(self) -> None:
        """Twee broden uit hetzelfde deeg maken er geen twee degen van."""
        deeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        for naam in ("Brood A", "Brood B"):
            wrapper = Recipe.objects.create(name=naam, tenant=self.tenant)
            RecipeComposition.objects.create(
                parent_recipe=wrapper, child_recipe=deeg, role=ComponentRole.BASISDEEG
            )
        self.assertEqual(beschikbare_degen(self.tenant), [(deeg.pk, "Wit deeg")])


class BeschikbareDegenTenantTests(TwoTenantTestCase):
    """Het deeg van een andere bakkerij staat niet in de keuzelijst."""

    def test_deeg_van_een_andere_bakkerij_telt_niet(self) -> None:
        deeg = Recipe.objects.create(name="Wit deeg", tenant=self.other_tenant)
        wrapper = Recipe.objects.create(name="Brood", tenant=self.other_tenant)
        RecipeComposition.objects.create(
            parent_recipe=wrapper, child_recipe=deeg, role=ComponentRole.BASISDEEG
        )
        self.assertEqual(beschikbare_degen(self.tenant), [])
