"""Het productgewicht volgt een recept per batch (PLAN_RECEPT_STUK_OF_BATCH, besluit 2a)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.batch_yield import herleid_batch_stuksgewichten
from recipes.services.productgewicht import (
    afleidstand,
    kies_bij_per_batch,
    kies_hele_batches,
    zet_productgewichten,
)
from recipes.services.recipe_update import update_recipe_production


class ZetProductgewichtenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            final_weight=Decimal("142.86"),
            default_quantity=42,
            batch_invoer=True,
            production_loss=0,
            bake_loss=0,
        )
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem", category="bloem")
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=bloem, amount_grams=Decimal("6000"), percentage=100
        )
        self.koek = self._product("Boterkoek", gewicht=143)
        self.rond = self._product("Boterkoek rond", stuks=4, gewicht=900)

    def _product(
        self, naam: str, *, gewicht: int | None = None, stuks: int | None = None
    ) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"PG-{naam}",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=gewicht,
            stuks_per_batch=stuks,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

    def _vorig(self, **anders: object) -> object:
        """De stand van vóór een opslag; *anders* = wat er toen anders stond."""
        stand = afleidstand(self.recept)
        for veld, waarde in anders.items():
            setattr(stand, veld, waarde)
        return stand

    def test_ingevuld_gewicht_blijft_staan_ook_als_de_batch_iets_anders_geeft(self) -> None:
        """Besluit productowner 10 dec 2026 ("dan is het namelijk een keuze"): niets stil overschrijven."""
        gewijzigd = zet_productgewichten(
            self.recept, vorig=self._vorig(gebakken=Decimal("4200")), actor=self.user
        )
        self.rond.refresh_from_db()
        self.assertEqual(self.rond.weight_grams, 900)  # de batch geeft 1500: de bakker kiest
        self.assertEqual(gewijzigd, [])
        self.assertFalse(ActivityLog.objects.filter(action="product_gewicht_uit_recept").exists())

    def test_vult_leeg_gewicht_op_hele_grammen(self) -> None:
        Product.objects.filter(pk=self.rond.pk).update(weight_grams=None)
        gewijzigd = zet_productgewichten(
            self.recept, vorig=self._vorig(gebakken=Decimal("4200")), actor=self.user
        )
        self.koek.refresh_from_db()
        self.rond.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 143)  # klopte al
        self.assertEqual(self.rond.weight_grams, 1500)  # 142,86 x 42 / 4
        self.assertEqual(gewijzigd, [self.rond.pk])
        log = ActivityLog.objects.get(action="product_gewicht_uit_recept")
        self.assertEqual(log.target_id, self.rond.pk)
        self.assertEqual(log.changes["weight_grams"], [None, 1500])

    def test_product_zonder_eigen_stuks_naast_andere_houdt_zijn_gewicht(self) -> None:
        # Kokosmakroon: meer producten op hetzelfde recept (12, 51 en 102 g) zonder eigen stuks.
        # Ook het bovenste op naam ("Boterkoek" hier, "Kleine kokosmakroontjes" daar) blijft.
        Product.objects.filter(pk=self.koek.pk).update(weight_grams=12)
        Product.objects.filter(pk=self.rond.pk).update(weight_grams=None)
        groot = self._product("Boterkoek zz-plak", gewicht=102)
        kies_hele_batches(self.koek)  # zoals migratie 0097 het vastlegt: naast andere producten
        gewijzigd = zet_productgewichten(
            self.recept, vorig=self._vorig(gebakken=Decimal("4200")), actor=self.user
        )
        self.koek.refresh_from_db()
        groot.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 12)
        self.assertEqual(groot.weight_grams, 102)
        self.assertEqual(gewijzigd, [self.rond.pk])  # alleen het product met eigen stuks

    def test_enig_product_zonder_eigen_stuks_vult_leeg_gewicht(self) -> None:
        self.rond.delete()
        Product.objects.filter(pk=self.koek.pk).update(weight_grams=None)
        zet_productgewichten(self.recept, vorig=self._vorig(gebakken=Decimal("4200")))
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 143)

    def test_enig_product_zonder_eigen_stuks_houdt_ingevuld_gewicht(self) -> None:
        self.rond.delete()
        Product.objects.filter(pk=self.koek.pk).update(weight_grams=100)
        zet_productgewichten(self.recept, vorig=self._vorig(gebakken=Decimal("4200")))
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 100)

    def test_variant_met_eigen_batchrecept_zonder_stuks_houdt_zijn_gewicht(self) -> None:
        """Koude blik 6 dec 2026, laag 4: hij rekent per stuk (werkvel), zijn gewicht is invoer."""
        self.rond.delete()
        ouder = Product.objects.create(
            tenant=self.tenant, name="Ouder", sku="PG-ouder", vat_category=self.vat_laag
        )
        Product.objects.filter(pk=self.koek.pk).update(weight_grams=100, parent=ouder)
        self.koek.refresh_from_db()
        kies_hele_batches(self.koek)  # onder een ouder gehangen: opnieuw gekoppeld
        zet_productgewichten(self.recept, vorig=self._vorig(gebakken=Decimal("4200")))
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 100)

    def test_zonder_wijziging_van_het_recept_blijft_een_afwijkend_gewicht_staan(self) -> None:
        # Koude blik 6 dec 2026, middel 3: product 800 g naast een recept van 812 g werd bij
        # elke opslag 812 g. Verandert het afgeleide gewicht niet, dan blijft het product.
        self.assertEqual(zet_productgewichten(self.recept, vorig=self._vorig()), [])
        self.rond.refresh_from_db()
        self.assertEqual(self.rond.weight_grams, 900)
        self.rond.delete()
        Product.objects.filter(pk=self.koek.pk).update(weight_grams=100)
        self.assertEqual(zet_productgewichten(self.recept, vorig=self._vorig()), [])
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 100)
        self.assertFalse(ActivityLog.objects.filter(action="product_gewicht_uit_recept").exists())

    def test_omzetten_naar_per_batch_telt_als_wijziging(self) -> None:
        Product.objects.filter(pk=self.rond.pk).update(weight_grams=None)  # leeg: wordt gevuld
        gewijzigd = zet_productgewichten(self.recept, vorig=self._vorig(batch_invoer=False))
        self.assertEqual(gewijzigd, [self.rond.pk])

    def test_per_stuk_blijft_het_productgewicht_invoer(self) -> None:
        self.recept.batch_invoer = False
        self.recept.save()
        self.assertEqual(
            zet_productgewichten(self.recept, vorig=self._vorig(gebakken=Decimal("42"))), []
        )
        self.rond.refresh_from_db()
        self.assertEqual(self.rond.weight_grams, 900)

    def test_productie_opslaan_vult_leeg_gewicht_en_laat_ingevuld_staan(self) -> None:
        update_recipe_production(recipe=self.recept, bake_loss=Decimal("10"))
        self.rond.refresh_from_db()
        self.assertEqual(self.rond.weight_grams, 900)  # ingevuld: de batch geeft 1350, bakker kiest
        Product.objects.filter(pk=self.rond.pk).update(weight_grams=None)
        update_recipe_production(recipe=self.recept, bake_loss=Decimal("20"))
        self.rond.refresh_from_db()
        self.assertEqual(self.rond.weight_grams, 1200)  # 6000 x 0,80 / 42 x 42 / 4

    def test_productie_opslaan_zet_final_weight_mee(self) -> None:
        update_recipe_production(recipe=self.recept, bake_loss=Decimal("10"))
        self.recept.refresh_from_db()
        self.rond.refresh_from_db()
        # 6000 g deeg x 0,90 / 42 stuks = 128,57 g; rond haalt er 4 uit de batch (1350 g)
        self.assertEqual(self.recept.final_weight, Decimal("128.57"))
        self.assertEqual(self.rond.weight_grams, 900)  # ingevuld gewicht verandert niet stil

    def test_ander_aantal_van_het_recept_met_zelfde_deeg_laat_eigen_stuks_staan(self) -> None:
        # 42 -> 40 per batch: rond haalt er nog steeds 4 uit dezelfde 6000 g.
        update_recipe_production(recipe=self.recept, default_quantity=40)
        self.rond.refresh_from_db()
        self.assertEqual(self.rond.weight_grams, 900)

    def test_productie_opslaan_zonder_wijziging_laat_het_gewicht_staan(self) -> None:
        update_recipe_production(recipe=self.recept, bake_loss=Decimal("0"))
        self.recept.refresh_from_db()
        self.rond.refresh_from_db()
        self.assertEqual(self.recept.final_weight, Decimal("142.86"))
        self.assertEqual(self.rond.weight_grams, 900)  # stond ernaast en blijft zo

    def test_verlies_herleiden_vult_leeg_gewicht_en_laat_ingevuld_staan(self) -> None:
        Product.objects.filter(pk=self.rond.pk).update(weight_grams=None)
        Recipe.objects.filter(pk=self.recept.pk).update(final_weight=Decimal("100"))
        herleid_batch_stuksgewichten(self.tenant, [self.recept.pk], actor=None)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 143)
        self.rond.refresh_from_db()
        self.assertEqual(self.rond.weight_grams, 1500)


class ZetStuksPerBatchTests(ZetProductgewichtenTests):
    def test_zet_stuks_ingevuld_gewicht_blijft_staan(self) -> None:
        from recipes.services.productgewicht import zet_stuks_per_batch

        zet_stuks_per_batch(self.recept, self.koek.pk, 21, actor=self.user)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.stuks_per_batch, 21)
        self.assertEqual(self.koek.weight_grams, 143)  # de batch geeft nu 286: de bakker kiest
        self.assertTrue(ActivityLog.objects.filter(action="product_stuks_per_batch").exists())

    def test_zet_stuks_vult_leeg_gewicht(self) -> None:
        from recipes.services.productgewicht import zet_stuks_per_batch

        Product.objects.filter(pk=self.koek.pk).update(weight_grams=None)
        zet_stuks_per_batch(self.recept, self.koek.pk, 21, actor=self.user)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 286)  # 142,86 x 42 / 21

    def test_weigert_ander_product_en_per_stuk(self) -> None:
        from recipes.services.productgewicht import zet_stuks_per_batch

        vreemd = Product.objects.create(
            tenant=self.tenant, name="Vreemd", sku="PG-V", vat_category=self.vat_laag
        )
        with self.assertRaises(ValueError):
            zet_stuks_per_batch(self.recept, vreemd.pk, 4)
        self.recept.batch_invoer = False
        self.recept.save()
        with self.assertRaises(ValueError):
            zet_stuks_per_batch(self.recept, self.koek.pk, 4)


class ZetProductgewichtPerStukTests(MadeFlowTestCase):
    """3a (besluit sessie-manager 5 dec 2026): per stuk alleen wat de bakker typt."""

    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Masteluin",
            final_weight=Decimal("1050"),
            default_quantity=1,
            batch_invoer=False,
        )
        self.bon = Product.objects.create(
            tenant=self.tenant,
            name="Bon Chou",
            sku="PG-B",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=750,
        )
        self.mast = Product.objects.create(
            tenant=self.tenant,
            name="Masteluin",
            sku="PG-M",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=1050,
        )

    def test_zet_alleen_het_getypte_product(self) -> None:
        from recipes.services.productgewicht import zet_productgewicht

        zet_productgewicht(self.recept, self.mast.pk, 1000, actor=self.user)
        self.mast.refresh_from_db()
        self.bon.refresh_from_db()
        self.recept.refresh_from_db()
        self.assertEqual(self.mast.weight_grams, 1000)
        self.assertEqual(self.bon.weight_grams, 750)  # bovenste op naam blijft
        self.assertEqual(self.recept.final_weight, Decimal("1050"))  # rekenmaat volgt niet
        log = ActivityLog.objects.get(action="product_gewicht_vanaf_recept")
        self.assertEqual(log.changes["weight_grams"], [1050, 1000])

    def test_opslaan_per_stuk_trekt_niets_gelijk(self) -> None:
        # R16e: geen stuksgewicht meer als invoer; een ander aantal trekt de producten niet gelijk.
        update_recipe_production(
            recipe=self.recept, default_quantity=self.recept.default_quantity + 1
        )
        self.bon.refresh_from_db()
        self.mast.refresh_from_db()
        self.assertEqual((self.bon.weight_grams, self.mast.weight_grams), (750, 1050))

    def test_weigert_per_batch_en_vreemd_product(self) -> None:
        from recipes.services.productgewicht import zet_productgewicht

        vreemd = Product.objects.create(
            tenant=self.tenant, name="Vreemd", sku="PG-V2", vat_category=self.vat_laag
        )
        with self.assertRaises(ValueError):
            zet_productgewicht(self.recept, vreemd.pk, 80)
        with self.assertRaises(ValueError):
            zet_productgewicht(self.recept, self.mast.pk, 0)

    def test_per_batch_alleen_het_product_dat_per_stuk_rekent(self) -> None:
        # Koude blik 6 dec 2026, middel 1: Kokosmakroon (meer producten zonder eigen aantal
        # onder een recept per batch) rekent per stuk met zijn eigen gewicht; dat gewicht moet
        # in de proef te wijzigen zijn. Met een eigen aantal volgt het uit het deeg.
        from recipes.services.productgewicht import zet_productgewicht

        self.recept.batch_invoer = True
        self.recept.save()
        kies_bij_per_batch(self.recept)
        zet_productgewicht(self.recept, self.mast.pk, 1000)
        self.mast.refresh_from_db()
        self.bon.refresh_from_db()
        self.assertEqual((self.mast.weight_grams, self.bon.weight_grams), (1000, 750))
        Product.objects.filter(pk=self.mast.pk).update(stuks_per_batch=2)
        self.mast.refresh_from_db()
        kies_hele_batches(self.mast)
        with self.assertRaises(ValueError):
            zet_productgewicht(self.recept, self.mast.pk, 80)
        zet_productgewicht(self.recept, self.bon.pk, 700)  # zonder eigen aantal: nog steeds
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Masteluin half",
            sku="PG-MH",
            vat_category=self.vat_laag,
            parent=self.mast,
            weight_grams=500,
        )
        zet_productgewicht(self.recept, variant.pk, 520)
        variant.refresh_from_db()
        self.assertEqual(variant.weight_grams, 520)

    def test_rekent_per_stuk_volgt_het_werkvel(self) -> None:
        from recipes.services.productgewicht import rekent_per_stuk

        self.assertTrue(rekent_per_stuk(self.recept, self.mast))  # recept per stuk
        self.recept.batch_invoer = True
        self.recept.save()
        kies_bij_per_batch(self.recept)
        self.assertTrue(rekent_per_stuk(self.recept, self.mast))  # naast Bon Chou
        self.bon.delete()
        self.assertTrue(rekent_per_stuk(self.recept, self.mast))  # het veld, geen telling
        kies_hele_batches(self.mast)
        self.assertFalse(rekent_per_stuk(self.recept, self.mast))  # enig product
        self.mast.hele_batches = False
        self.mast.stuks_per_batch = 2
        kies_hele_batches(self.mast)
        self.assertFalse(rekent_per_stuk(self.recept, self.mast))  # eigen aantal

    def test_per_batch_enig_product_volgt_het_deeg(self) -> None:
        from recipes.services.productgewicht import zet_productgewicht

        self.bon.delete()
        self.recept.batch_invoer = True
        self.recept.save()
        kies_bij_per_batch(self.recept)
        with self.assertRaises(ValueError):
            zet_productgewicht(self.recept, self.mast.pk, 80)


class VolgtReceptversieTests(MadeFlowTestCase):
    """``volgt_receptversie``: alleen met receptversies aan en een (geërfd) recept."""

    def test_volgt_receptversie(self) -> None:
        from recipes.services.productgewicht import volgt_receptversie

        recept = Recipe.objects.create(tenant=self.tenant, name="Boterkoek")
        self.koek = Product.objects.create(
            tenant=self.tenant,
            name="Koek",
            sku="PG-koek",
            vat_category=self.vat_laag,
            recipe=recept,
        )
        self.assertFalse(volgt_receptversie(self.koek))
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.koek.refresh_from_db()
        self.assertTrue(volgt_receptversie(self.koek))
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Koek",
            sku="PG-var",
            vat_category=self.vat_laag,
            parent=self.koek,
        )
        self.assertTrue(volgt_receptversie(variant))
        los = Product.objects.create(
            tenant=self.tenant, name="Los", sku="PG-los", vat_category=self.vat_laag
        )
        self.assertFalse(volgt_receptversie(los))

    def test_alleen_wat_in_het_blok_van_het_recept_staat(self) -> None:
        # Koude blik 6 dec 2026: een product dat niet in het blok staat (zelf niet actief, of
        # een variant van een inactieve ouder) heeft geen proef en mag dus niet op slot.
        from recipes.services.productgewicht import volgt_receptversie
        from recipes.services.rekenblad_producten import gekoppelde_producten

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        recept = Recipe.objects.create(tenant=self.tenant, name="Boterkoek")
        ouder = Product.objects.create(
            tenant=self.tenant,
            name="Koek",
            sku="PG-ouder",
            vat_category=self.vat_laag,
            recipe=recept,
            is_active=False,
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Koek",
            sku="PG-kind",
            vat_category=self.vat_laag,
            parent=ouder,
        )
        self.assertEqual(gekoppelde_producten(recept), [])
        self.assertFalse(volgt_receptversie(ouder))
        self.assertFalse(volgt_receptversie(variant))
        Product.objects.filter(pk=ouder.pk).update(is_active=True)
        ouder.refresh_from_db()
        variant.refresh_from_db()
        self.assertEqual(gekoppelde_producten(recept), [ouder, variant])
        self.assertTrue(volgt_receptversie(ouder))
        self.assertTrue(volgt_receptversie(variant))

    def test_melding_verwijst_naar_een_proef(self) -> None:
        from recipes.services.productgewicht import volgt_recept_melding

        self.assertIn("proef", volgt_recept_melding())


class GewichtBijKoppelenTests(MadeFlowTestCase):
    """Besluit productowner 9 dec (1a, 5a vervalt): koppelen leidt geen productgewicht meer af."""

    def setUp(self) -> None:
        super().setUp()
        from recipes.serializers import RecipeCreateSerializer
        from recipes.services.recept_aanmaken import maak_recept

        data = RecipeCreateSerializer(
            data={
                "name": "Bolletjesdeeg",
                "input_mode": "gram",
                "default_quantity": 20,
                "production_loss": "12",
                "bake_loss": "0",
                "batch_invoer": False,
                "ingredients": [
                    {"ingredient_name": "Tarwebloem", "amount_grams": "1000", "is_flour": True},
                    {"ingredient_name": "Water", "amount_grams": "600"},
                    {"ingredient_name": "Boter", "amount_grams": "80"},
                ],
            }
        )
        assert data.is_valid(), data.errors
        self.recept = maak_recept(self.tenant, dict(data.validated_data))

    def _koppel(self, *, gewicht: int | None = None) -> Product:
        from recipes.services.productgewicht import bij_koppelen

        product = Product.objects.create(
            tenant=self.tenant,
            name="Bolletje",
            sku="PG-bolletje",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=gewicht,
        )
        bij_koppelen(product, actor=self.user)
        product.refresh_from_db()
        return product

    def test_product_zonder_gewicht_krijgt_geen_afgeleid_gewicht(self) -> None:
        self.assertFalse(self.recept.batch_invoer)
        product = self._koppel()
        self.assertIsNone(product.weight_grams)
        self.assertFalse(
            ActivityLog.objects.filter(
                action="product_gewicht_uit_recept", target_id=product.pk
            ).exists()
        )

    def test_met_75_g_gaan_er_19_uit_de_batch_afwegen_85_23_g(self) -> None:
        """Het aantal volgt uit het product: 1.680 g deeg / (75 g / 0,88) = 19,7 -> 19."""
        from recipes.services.rekenblad import rekenblad

        product = self._koppel(gewicht=75)
        regel = next(p for p in rekenblad(self.recept)["producten"] if p["id"] == product.pk)
        self.assertEqual((regel["uit_batch"], regel["gewicht"], regel["afwegen"]), (19, 75, 85.23))

    def test_product_met_gewicht_houdt_het(self) -> None:
        self.assertEqual(self._koppel(gewicht=60).weight_grams, 60)


class VraagBijKoppelenTests(MadeFlowTestCase):
    """Besluit productowner 9 dec ("1a"): koppelen zonder gewicht vraagt per stuk het gewicht, per batch
    de stuks uit één batch; met gewicht, al gekoppeld of met varianten niets."""

    def setUp(self) -> None:
        super().setUp()
        self.stuk = Recipe.objects.create(tenant=self.tenant, name="Per stuk", batch_invoer=False)
        self.batch = Recipe.objects.create(tenant=self.tenant, name="Per batch", batch_invoer=True)

    def test_welk_veld(self) -> None:
        from recipes.services.productgewicht import vraag_bij_koppelen

        product = Product.objects.create(
            tenant=self.tenant, name="Koek", sku="PG-vraag", vat_category=self.vat_laag
        )
        gevallen: list[tuple[Product | None, dict[str, Any], str | None]] = [
            (None, {"recipe": self.stuk}, "weight_grams"),
            (None, {"recipe": self.batch}, "stuks_per_batch"),
            (None, {"recipe": self.batch, "stuks_per_batch": 12}, None),
            (None, {"recipe": self.batch, "weight_grams": 80}, None),
            (None, {}, None),
            (product, {"recipe": self.batch}, "stuks_per_batch"),
        ]
        for bestaand, attrs, verwacht in gevallen:
            with self.subTest(attrs=attrs, bestaand=bestaand is not None):
                self.assertEqual(vraag_bij_koppelen(bestaand, attrs), verwacht)
        product.recipe = self.batch
        product.save(update_fields=["recipe"])
        self.assertIsNone(vraag_bij_koppelen(product, {"recipe": self.batch}))


class GewichtKeuzesTests(MadeFlowTestCase):
    """``gewicht_keuzes``: geeft de batch een ander gewicht per stuk dan het product, dan kiest de
    bakker (besluit productowner 10 dec 2026, "1a dan is het namelijk een keuze")."""

    def setUp(self) -> None:
        super().setUp()
        # Voorbeeld de productowner: 125 kg deeg, 100 stuks, 15 % verlies = 1062,5 g per brood.
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Brood",
            final_weight=Decimal("1062.50"),
            batch_g=Decimal("125000"),
            default_quantity=100,
            batch_invoer=True,
            production_loss=0,
            bake_loss=15,
        )
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem", category="bloem")
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=bloem, amount_grams=Decimal("125000"), percentage=100
        )

    def _product(self, gewicht: int | None, *, stuks: int | None = 100) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku=f"GK-{gewicht}-{stuks}",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=gewicht,
            stuks_per_batch=stuks,
        )
        kies_hele_batches(product)
        return product

    def test_afwijkend_gewicht_geeft_een_keuze_met_beide_uitkomsten(self) -> None:
        from recipes.services.productgewicht import gewicht_keuzes

        product = self._product(1000)
        keuzes = gewicht_keuzes(self.recept)
        self.assertEqual(len(keuzes), 1)
        self.assertEqual(
            {k: keuzes[0][k] for k in ("product_id", "gewicht", "batch_gewicht", "stuks")},
            {"product_id": product.pk, "gewicht": 1000, "batch_gewicht": 1063, "stuks": 100},
        )
        # Keuze b: 125 kg x 0,85 = 106,25 kg gebakken, bij 1000 g per brood 106 stuks.
        self.assertEqual(keuzes[0]["stuks_voorstel"], 106)

    def test_gelijk_gewicht_geeft_geen_keuze(self) -> None:
        from recipes.services.productgewicht import gewicht_keuzes

        self._product(1063)
        self.assertEqual(gewicht_keuzes(self.recept), [])

    def test_leeg_gewicht_geeft_geen_keuze(self) -> None:
        from recipes.services.productgewicht import gewicht_keuzes

        self._product(None)
        self.assertEqual(gewicht_keuzes(self.recept), [])

    def test_per_stuk_geeft_geen_keuze(self) -> None:
        from recipes.services.productgewicht import gewicht_keuzes

        self._product(1000)
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=False)
        self.recept.refresh_from_db()
        self.assertEqual(gewicht_keuzes(self.recept), [])

    def test_product_dat_per_stuk_rekent_naast_andere_geeft_geen_keuze(self) -> None:
        from recipes.services.productgewicht import gewicht_keuzes

        self._product(1000)
        # Zonder eigen stuks naast een ander product rekent het met zijn eigen gewicht (werkvel).
        zonder = self._product(500, stuks=None)
        self.assertNotIn(zonder.pk, [k["product_id"] for k in gewicht_keuzes(self.recept)])

    def test_rekenblad_toont_de_keuze_en_niets_verandert_stil(self) -> None:
        from recipes.services.rekenblad_producten import rekenblad_producten

        product = self._product(1000)
        rij = rekenblad_producten(self.recept)[0]
        self.assertEqual(
            rij["gewicht_keuze"], {"gewicht": 1000, "batch_gewicht": 1063, "stuks_voorstel": 106}
        )
        product.refresh_from_db()
        self.assertEqual(product.weight_grams, 1000)
        gelijk = self._product(1063, stuks=100)
        gelijk.name = "Gelijk"
        self.assertIsNone(
            next(r for r in rekenblad_producten(self.recept) if r["id"] == gelijk.pk)[
                "gewicht_keuze"
            ]
        )

    def test_kies_gewicht_batch_zet_het_gewicht_en_stuk_houdt_het(self) -> None:
        from recipes.services.productgewicht import kies_gewicht, zet_producten_in_proef

        een = self._product(1000)
        kies_gewicht(self.recept, een.pk, "batch")
        een.refresh_from_db()
        self.assertEqual((een.weight_grams, een.stuks_per_batch), (1063, 100))

        twee = self._product(1000, stuks=99)
        zet_producten_in_proef(self.recept, [{"product_id": twee.pk, "gewicht_keuze": "stuk"}])
        twee.refresh_from_db()
        # Het getypte aantal blijft staan (klikproef 10 dec 2026: 90 werd stil 99).
        self.assertEqual(
            (twee.weight_grams, twee.stuks_per_batch, twee.hele_batches), (1000, 99, False)
        )
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            zet_producten_in_proef(self.recept, [{"product_id": twee.pk, "gewicht_keuze": "x"}])

    def test_gewicht_keuze_bij_opslaan_voor_het_productscherm(self) -> None:
        from recipes.services.productgewicht import gewicht_keuze_bij_opslaan

        # Voorbeeld de productowner: 1000 g bij 100 stuks uit 125 kg met 15 % verlies.
        self.assertEqual(
            gewicht_keuze_bij_opslaan(None, self.recept, 1000, 100),
            {"gewicht": 1000, "batch_gewicht": 1063, "stuks_voorstel": 106},
        )
        self.assertIsNone(gewicht_keuze_bij_opslaan(None, self.recept, 1063, 100))
        self.assertIsNone(gewicht_keuze_bij_opslaan(None, self.recept, None, 100))
        # Zonder eigen aantal naast een ander product rekent het product per stuk.
        andere = self._product(1063)
        self.assertIsNone(gewicht_keuze_bij_opslaan(None, self.recept, 1000, None))
        # Het enige product zonder eigen aantal rekent in hele batches (het aantal van het recept).
        andere.delete()
        self.assertIsNotNone(gewicht_keuze_bij_opslaan(None, self.recept, 1000, None))

    def test_keuze_b_houdt_het_getypte_aantal_en_rekent_per_stuk(self) -> None:
        """Klikproef 10 dec 2026 (KG Busbrood): product 1063 g na keuze a, in de proef 90 stuks
        getypt, dan b. Het product houdt 1063 g en de 90 stuks; de productie rekent per stuk
        (afwegen 1063 / 0,85), de 99 uit één batch is alleen informatie. Niets verandert stil."""
        from recipes.services.productgewicht import gewicht_keuzes, zet_producten_in_proef
        from recipes.services.rekenblad_producten import rekenblad_producten

        product = self._product(1063)
        # Keuze a: het stuk is een deel van de batch, 125 kg / 100 = 1250 g, gebakken 1062,5 g.
        rij_a = rekenblad_producten(self.recept)[0]
        self.assertEqual((rij_a["afwegen"], rij_a["gebakken"]), (1250.0, 1062.5))
        zet_producten_in_proef(self.recept, [{"product_id": product.pk, "stuks_per_batch": 90}])
        product.refresh_from_db()
        self.assertEqual(product.weight_grams, 1063)  # niet stil naar 1181
        [vraag] = gewicht_keuzes(self.recept)
        self.assertEqual((vraag["gewicht"], vraag["batch_gewicht"]), (1063, 1181))

        zet_producten_in_proef(self.recept, [{"product_id": product.pk, "gewicht_keuze": "stuk"}])
        product.refresh_from_db()
        self.assertEqual(
            (product.weight_grams, product.stuks_per_batch, product.hele_batches),
            (1063, 90, False),
        )
        self.assertEqual(gewicht_keuzes(self.recept), [])  # de vraag komt niet terug
        rij = rekenblad_producten(self.recept)[0]
        self.assertEqual(
            {k: rij[k] for k in ("per_stuk", "stuks_eigen", "uit_batch", "gebakken", "afwegen")},
            {
                "per_stuk": True,
                "stuks_eigen": 90,
                "uit_batch": 99,
                "gebakken": 1063.0,
                "afwegen": 1250.59,
            },
        )
        self.assertIsNone(rij["gewicht_keuze"])

    def test_nieuwe_stuks_na_keuze_b_brengen_de_vraag_terug(self) -> None:
        from recipes.services.productgewicht import (
            gewicht_keuzes,
            kies_gewicht,
            zet_producten_in_proef,
        )

        product = self._product(1063, stuks=90)
        kies_gewicht(self.recept, product.pk, "stuk")
        zet_producten_in_proef(self.recept, [{"product_id": product.pk, "stuks_per_batch": 80}])
        product.refresh_from_db()
        self.assertEqual((product.weight_grams, product.hele_batches), (1063, True))
        self.assertEqual([k["product_id"] for k in gewicht_keuzes(self.recept)], [product.pk])

    def test_gewicht_keuze_vraag_alleen_bij_een_verandering(self) -> None:
        from recipes.services.productgewicht import gewicht_keuze_vraag, kies_gewicht

        product = self._product(1000)
        # Ongewijzigd en al afwijkend: geen vraag (blokkeert niet).
        self.assertIsNone(gewicht_keuze_vraag(product, self.recept, 1000, 100))
        # Ander gewicht of andere stuks: wel.
        for gewicht, stuks, batch in ((990, 100, 1063), (1000, 50, 2125)):
            vraag = gewicht_keuze_vraag(product, self.recept, gewicht, stuks)
            self.assertEqual(vraag and vraag["batch_gewicht"], batch)
        # Nieuw product en geen recept.
        self.assertIsNotNone(gewicht_keuze_vraag(None, self.recept, 1000, 100))
        self.assertIsNone(gewicht_keuze_vraag(None, None, 1000, 100))
        # Na keuze b rekent het product per stuk: een ander gewicht is invoer, geen vraag.
        kies_gewicht(self.recept, product.pk, "stuk")
        product.refresh_from_db()
        self.assertIsNone(gewicht_keuze_vraag(product, self.recept, 1100, 100))
        # Andere stuks: de batch telt weer, de vraag komt terug.
        self.assertIsNotNone(gewicht_keuze_vraag(product, self.recept, 1000, 90))

    def test_gewicht_keuze_vraag_niet_voor_een_variant(self) -> None:
        from recipes.services.productgewicht import gewicht_keuze_vraag

        ouder = self._product(1063)
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood heel",
            sku="GK-variant",
            vat_category=self.vat_laag,
            parent=ouder,
            weight_grams=1000,
        )
        self.assertIsNone(gewicht_keuze_vraag(variant, self.recept, 900, 100))
