"""Tests voor het deeggewicht per product: de rekenregel en het fail-closed gedrag."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from products.models import DoughPool, DoughPoolMember, Product
from products.services.dough_weight import (
    DoughWeightError,
    dough_grams_for,
    dough_grams_for_members,
)
from recipes.models import Recipe


class DoughGramsForTests(MadeFlowTestCase):
    """De rekenregel: stuksgewicht gedeeld door wat na beide verliezen overblijft."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Wit basisdeeg",
            production_loss=Decimal("2.0"),
            bake_loss=Decimal("12.0"),
        )

    def test_brood_van_800_gram_kost_927_64_gram_deeg(self) -> None:
        """Het kengetal uit het plan, gemeten op de rekenmotor: 800 / (0,98 x 0,88) = 927,64."""
        product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, weight_grams=800, recipe=self.recipe
        )
        self.assertEqual(dough_grams_for(product), Decimal("927.64"))

    def test_gewicht_is_lineair_in_het_aantal(self) -> None:
        """Het getal is per stuk; tien stuks is exact tien keer zoveel."""
        product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, weight_grams=800, recipe=self.recipe
        )
        per_stuk = dough_grams_for(product)
        self.assertEqual(per_stuk * 10, Decimal("9276.40"))
        self.assertEqual(per_stuk * 250, Decimal("231910.00"))

    def test_zonder_recept_gelden_de_bakkerij_defaults(self) -> None:
        """Driekwart van de producten heeft geen recept en moet toch wegen."""
        self.tenant.default_production_loss = Decimal("2.0")
        self.tenant.default_bake_loss = Decimal("12.0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        product = Product.objects.create(name="Pistolet", tenant=self.tenant, weight_grams=800)
        self.assertEqual(dough_grams_for(product), Decimal("927.64"))

    def test_recept_zonder_eigen_verlies_volgt_de_bakkerij(self) -> None:
        self.tenant.default_production_loss = Decimal("2.0")
        self.tenant.default_bake_loss = Decimal("12.0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        recept = Recipe.objects.create(tenant=self.tenant, name="Standaard")
        product = Product.objects.create(
            name="Tarwebrood", tenant=self.tenant, weight_grams=800, recipe=recept
        )
        self.assertEqual(dough_grams_for(product), Decimal("927.64"))

    def test_handmatig_gewicht_wint_van_de_berekening(self) -> None:
        """Het reparatieluik voor een stuksgewicht dat niet klopt."""
        product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, weight_grams=800, recipe=self.recipe
        )
        self.assertEqual(
            dough_grams_for(product, Decimal("950.00")),
            Decimal("950.00"),
        )

    def test_handmatig_gewicht_werkt_zonder_stuksgewicht(self) -> None:
        product = Product.objects.create(name="Taart", tenant=self.tenant)
        self.assertEqual(dough_grams_for(product, Decimal("1200.00")), Decimal("1200.00"))


class DoughGramsFailClosedTests(MadeFlowTestCase):
    """Nooit stil 0 gram: dat zou oneindig veel broden uit een pot betekenen."""

    def test_zonder_gewicht_faalt_expliciet(self) -> None:
        product = Product.objects.create(name="Taart", tenant=self.tenant)
        with self.assertRaises(DoughWeightError):
            dough_grams_for(product)

    def test_stuksgewicht_nul_faalt_expliciet(self) -> None:
        product = Product.objects.create(name="Taart", tenant=self.tenant, weight_grams=0)
        with self.assertRaises(DoughWeightError):
            dough_grams_for(product)

    def test_handmatig_gewicht_nul_faalt_expliciet(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, weight_grams=800)
        with self.assertRaises(DoughWeightError):
            dough_grams_for(product, Decimal("0.00"))

    def test_negatief_productieverlies_faalt_expliciet(self) -> None:
        """Deeg kan niet aangroeien; een negatief verlies is invoer-rot."""
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Rot recept",
            production_loss=Decimal("-5.0"),
            bake_loss=Decimal("10.0"),
        )
        product = Product.objects.create(
            name="Brood", tenant=self.tenant, weight_grams=800, recipe=recept
        )
        with self.assertRaises(DoughWeightError):
            dough_grams_for(product)

    def test_negatief_bakverlies_faalt_expliciet(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Rot recept",
            production_loss=Decimal("5.0"),
            bake_loss=Decimal("-200.0"),
        )
        product = Product.objects.create(
            name="Brood", tenant=self.tenant, weight_grams=800, recipe=recept
        )
        with self.assertRaises(DoughWeightError):
            dough_grams_for(product)


class DoughGramsBulkTests(MadeFlowTestCase):
    """De bulk-variant voor de webshop-lijst: geen query per product."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = DoughPool.objects.create(name="Wit basisdeeg", tenant=self.tenant)
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Wit basisdeeg",
            production_loss=Decimal("2.0"),
            bake_loss=Decimal("12.0"),
        )

    def _lid(self, naam: str, gewicht: int | None, handmatig: Decimal | None = None) -> Product:
        product = Product.objects.create(
            name=naam, tenant=self.tenant, weight_grams=gewicht, recipe=self.recipe
        )
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=handmatig,
        )
        return product

    def test_gewichten_per_product_id(self) -> None:
        brood = self._lid("Desembrood", 800)
        pistolet = self._lid("Pistolet", 50)
        weights = dough_grams_for_members(DoughPoolMember.objects.for_tenant(self.tenant))
        self.assertEqual(weights.grams[brood.pk], Decimal("927.64"))
        self.assertEqual(weights.grams[pistolet.pk], Decimal("57.98"))  # 50 / (0,98 x 0,88)
        self.assertEqual(weights.unweighable, ())

    def test_onweegbaar_lid_sloopt_de_lijst_niet(self) -> None:
        """De webshop moet blijven werken, maar het gat mag niet 0 gram heten."""
        brood = self._lid("Desembrood", 800)
        taart = self._lid("Taart", None)
        weights = dough_grams_for_members(DoughPoolMember.objects.for_tenant(self.tenant))
        self.assertEqual(weights.grams, {brood.pk: Decimal("927.64")})
        self.assertEqual(weights.unweighable, (taart.pk,))
        self.assertNotIn(taart.pk, weights.grams)

    def test_handmatig_gewicht_wint_ook_in_bulk(self) -> None:
        taart = self._lid("Taart", None, Decimal("1200.00"))
        weights = dough_grams_for_members(DoughPoolMember.objects.for_tenant(self.tenant))
        self.assertEqual(weights.grams[taart.pk], Decimal("1200.00"))
        self.assertEqual(weights.unweighable, ())

    def test_bulk_doet_geen_query_per_product(self) -> None:
        """Het query-budget van de webshop-lijst mag niet met de pot meeschalen."""
        for index in range(8):
            self._lid(f"Brood {index}", 800)
        members = DoughPoolMember.objects.for_tenant(self.tenant).select_related(
            "product", "product__recipe"
        )
        with self.assertNumQueries(1):
            weights = dough_grams_for_members(members)
        self.assertEqual(len(weights.grams), 8)

    def test_bulk_zonder_recept_blijft_binnen_een_query(self) -> None:
        """Zonder recept leest de verliesfactor de bakkerij-defaults.

        Dat is een tweede pad naar de database (``product.tenant``) dat zonder
        select_related per product een query zou kosten. De caller moet die
        relatie meenemen; deze test bewaakt dat de service er niet zelf een
        maakt.
        """
        for index in range(8):
            product = Product.objects.create(
                name=f"Pistolet {index}", tenant=self.tenant, weight_grams=50
            )
            DoughPoolMember.objects.create(pool=self.pool, product=product, tenant=self.tenant)
        members = DoughPoolMember.objects.for_tenant(self.tenant).select_related(
            "product", "product__recipe", "product__tenant"
        )
        with self.assertNumQueries(1):
            weights = dough_grams_for_members(members)
        self.assertEqual(len(weights.grams), 8)

    def test_bulk_met_recept_zonder_eigen_verlies_blijft_binnen_een_query(self) -> None:
        """De cascade valt dan door naar ``recipe.tenant``: derde pad, zelfde eis."""
        recept = Recipe.objects.create(tenant=self.tenant, name="Zonder eigen verlies")
        for index in range(8):
            product = Product.objects.create(
                name=f"Bol {index}", tenant=self.tenant, weight_grams=60, recipe=recept
            )
            DoughPoolMember.objects.create(pool=self.pool, product=product, tenant=self.tenant)
        members = DoughPoolMember.objects.for_tenant(self.tenant).select_related(
            "product", "product__recipe", "product__recipe__tenant"
        )
        with self.assertNumQueries(1):
            weights = dough_grams_for_members(members)
        self.assertEqual(len(weights.grams), 8)


class DeegPerStukUitBerekenTests(MadeFlowTestCase):
    """R8b1: het deeg per stuk is wat ``bereken`` voor één stuk afweegt, op 0,01 g."""

    def setUp(self) -> None:
        super().setUp()
        from recipes.models import Ingredient, RecipeIngredient

        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Deeg R8b1",
            final_weight=Decimal("142.86"),
            default_quantity=42,
            production_loss=Decimal("3.0"),
            bake_loss=Decimal("11.0"),
        )
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem R8b1", category="meel")
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=bloem, percentage=100, amount_grams=6000, is_flour=True
        )
        self.pool = DoughPool.objects.create(tenant=self.tenant, name="Pot R8b1")

    def _bereken(self, product: Product) -> Decimal:
        from recipes.services.calc.bereken import Bestelling, bereken, recept_van

        recept = recept_van(product)
        assert recept is not None
        uitkomst = bereken(recept, Bestelling(product, 1, hele_batches=False))
        return uitkomst.total_dough_weight.quantize(Decimal("0.01"))

    def test_per_stuk_en_batchproduct_gelijk_aan_bereken(self) -> None:
        stuk = Product.objects.create(
            name="Brood R8b1", tenant=self.tenant, weight_grams=801, recipe=self.recept
        )
        self.assertEqual(dough_grams_for(stuk), self._bereken(stuk))
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=True)
        koek = Product.objects.create(
            name="Koek R8b1",
            tenant=self.tenant,
            weight_grams=143,
            recipe=Recipe.objects.get(pk=self.recept.pk),
            stuks_per_batch=42,
        )
        self.assertEqual(dough_grams_for(koek), self._bereken(koek))

    def test_variant_zonder_eigen_recept_leent_het_recept_van_de_ouder(self) -> None:
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        ouder = Product.objects.create(
            name="Ouder R8b1", tenant=self.tenant, weight_grams=500, recipe=self.recept
        )
        variant = Product.objects.create(
            name="Variant R8b1",
            tenant=self.tenant,
            weight_grams=500,
            parent=ouder,
            variant_name="Groot",
        )
        lid = DoughPoolMember.objects.create(pool=self.pool, product=variant, tenant=self.tenant)

        verwacht = self._bereken(variant)
        self.assertEqual(dough_grams_for(variant), verwacht)
        self.assertGreater(verwacht, Decimal("500"))  # het verlies van het recept, niet 0 %
        leden = DoughPoolMember.objects.for_tenant(self.tenant).select_related(
            "product", "product__recipe", "product__tenant", "product__recipe__tenant"
        )
        with self.assertNumQueries(2):  # de leden, en de ouders samen
            gewichten = dough_grams_for_members(leden)
        self.assertEqual(gewichten.grams[lid.product_id], verwacht)

    def test_zonder_recept_en_zonder_gewicht_blijft_een_fout(self) -> None:
        product = Product.objects.create(name="Los R8b1", tenant=self.tenant)
        with self.assertRaises(DoughWeightError):
            dough_grams_for(product)
