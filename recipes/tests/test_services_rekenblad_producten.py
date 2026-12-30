"""De producten op het rekenblad (PLAN_RECEPT_STUK_OF_BATCH deel B): zelfde getallen als productie."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.models import Recipe
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.rekenblad_producten import gekoppelde_producten, rekenblad_producten


class _Basis(TwoTenantTestCase):
    def _recept(
        self, *, batch: bool, gewicht: str = "142.86", verlies: int = 0, naam: str = "Boterkoek"
    ) -> Recipe:
        # R16f: per batch volgt het stuk uit de batch (batch / verlies / aantal); de batch past
        # bij het stuksgewicht van de test (42 x stuk x verlies).
        factor = 1 / (1 - Decimal(verlies) / 100)
        return Recipe.objects.create(
            tenant=self.tenant,
            name=naam,
            final_weight=Decimal(gewicht),
            batch_g=Decimal(gewicht) * 42 * factor,
            default_quantity=42,
            batch_invoer=batch,
            production_loss=verlies,
            bake_loss=0,
        )

    def _product(
        self,
        naam: str,
        recept: Recipe | None,
        *,
        gewicht: int | None = None,
        stuks: int | None = None,
        ouder: Product | None = None,
        actief: bool = True,
    ) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"RB-{naam}",
            vat_category=self.vat_laag,
            recipe=recept,
            weight_grams=gewicht,
            stuks_per_batch=stuks,
            parent=ouder,
            variant_name="Variant" if ouder else "",
            is_active=actief,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product


class RekenbladProductenTests(_Basis):
    def test_per_batch_elk_product_zijn_eigen_aantal(self) -> None:
        recept = self._recept(batch=True, verlies=10)
        self._product("Boterkoek", recept, gewicht=143, stuks=42)
        self._product("Boterkoek rond", recept, stuks=4)
        regels = {r["naam"]: r for r in rekenblad_producten(recept)}

        self.assertEqual(regels["Boterkoek"]["stuks"], 42)
        self.assertEqual(regels["Boterkoek"]["stuks_eigen"], 42)
        self.assertFalse(regels["Boterkoek"]["per_stuk"])
        self.assertEqual(regels["Boterkoek"]["gebakken"], 142.86)
        self.assertEqual(regels["Boterkoek"]["afwegen"], 158.73)  # 142,86 / 0,90
        self.assertEqual(regels["Boterkoek"]["gewicht"], 143.0)

        self.assertEqual(regels["Boterkoek rond"]["stuks"], 4)
        self.assertEqual(regels["Boterkoek rond"]["stuks_eigen"], 4)
        self.assertEqual(regels["Boterkoek rond"]["gebakken"], 1500.03)  # zelfde deeg, 4 stuks
        self.assertIsNone(regels["Boterkoek rond"]["gewicht"])

    def test_per_stuk_elk_product_zijn_eigen_gewicht(self) -> None:
        recept = self._recept(batch=False, gewicht="80", verlies=15)
        self._product("Croissant", recept, gewicht=80)
        self._product("Mini-croissant", recept, gewicht=30)
        self._product("Zonder gewicht", recept)
        regels = {r["naam"]: r for r in rekenblad_producten(recept)}

        self.assertIsNone(regels["Croissant"]["stuks"])
        self.assertEqual(regels["Croissant"]["gebakken"], 80.0)
        self.assertEqual(regels["Croissant"]["afwegen"], 94.12)  # 80 / 0,85
        self.assertEqual(regels["Mini-croissant"]["afwegen"], 35.29)  # 30 / 0,85
        self.assertIsNone(regels["Zonder gewicht"]["gebakken"])
        self.assertIsNone(regels["Zonder gewicht"]["afwegen"])

    def test_verlies_staat_naast_verkoop_en_afwegen(self) -> None:
        """De productowner 9 dec 2026: verkoopgewicht, verlies en afweeggewicht naast elkaar, uit de server;
        verlies is een percentage van het deeg (besluit productowner 10 dec 2026): afwegen = verkoop /
        (1 - verlies), dezelfde som als het werkvel (525 g, 15 % -> 617,65)."""
        recept = self._recept(batch=False, gewicht="525", verlies=15)
        self._product("Baguette de seigle", recept, gewicht=525)
        regel = rekenblad_producten(recept)[0]
        self.assertEqual(
            (regel["gebakken"], regel["verlies_pct"], regel["afwegen"]), (525.0, 15.0, 617.65)
        )
        recept.bake_loss = 5
        recept.save(update_fields=["bake_loss"])
        # 1 - 0,85 x 0,95 = 19,25 %
        self.assertEqual(rekenblad_producten(recept)[0]["verlies_pct"], 19.3)

    def test_variant_staat_onder_zijn_ouder_en_inactief_valt_weg(self) -> None:
        recept = self._recept(batch=True)
        ouder = self._product("Desembrood", recept)
        self._product("Desembrood half", None, stuks=84, ouder=ouder)
        self._product("Appeltaart", recept)
        self._product("Oud", recept, actief=False)
        ander = self._recept(batch=False, naam="Ander")
        self._product("Eigen recept", ander, ouder=ouder)

        namen = [p.name for p in gekoppelde_producten(recept)]
        self.assertEqual(namen, ["Appeltaart", "Desembrood", "Desembrood half"])
        variant = rekenblad_producten(recept)[2]
        self.assertEqual(variant["variant_van"], ouder.pk)
        self.assertEqual(variant["stuks"], 84)
        self.assertEqual(variant["gebakken"], 71.43)

    def test_andere_bakkerij_telt_niet_mee(self) -> None:
        recept = self._recept(batch=True)
        Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            sku="RB-VREEMD",
            vat_category=self.other_vat_laag,
            recipe=recept,
        )
        self.assertEqual(rekenblad_producten(recept), [])

    # --- koude blik 5 dec 2026: het blok toont hetzelfde als het werkvel (plant_hele_batches)

    def test_kokosmakroon_twee_producten_zonder_eigen_aantal_per_stuk(self) -> None:
        recept = self._recept(batch=True, gewicht="59.82", naam="Kokosmakroon")
        klein = self._product("Kokos klein", recept, gewicht=12)
        self._product("Kokos groot", recept, gewicht=102)
        kies_hele_batches(klein)  # zoals migratie 0097 het vastlegt (beide gekoppeld)
        regels = {r["naam"]: r for r in rekenblad_producten(recept)}
        for naam, gram in (("Kokos klein", 12.0), ("Kokos groot", 102.0)):
            self.assertTrue(regels[naam]["per_stuk"], naam)
            self.assertIsNone(regels[naam]["stuks"], naam)
            self.assertEqual(regels[naam]["gebakken"], gram, naam)
        # 59,82 g x 42 = 2512,44 g gebakken per batch: 209 kleine of 24 grote (ter informatie).
        self.assertEqual(regels["Kokos klein"]["uit_batch"], 209)
        self.assertEqual(regels["Kokos groot"]["uit_batch"], 24)

    def test_stuks_uit_batch_alleen_voor_een_product_dat_per_stuk_rekent(self) -> None:
        from recipes.services.rekenblad_producten import stuks_uit_batch

        recept = self._recept(batch=True)  # 142,86 g x 42 = 6000,12 g per batch
        met = self._product("Met", recept, gewicht=143, stuks=21)
        zonder = self._product("Zonder", recept, gewicht=150)
        leeg = self._product("Leeg", recept)
        regels = {r["naam"]: r for r in rekenblad_producten(recept)}
        self.assertIsNone(regels["Met"]["uit_batch"])  # eigen aantal: de stuks staan er al
        self.assertEqual(regels["Zonder"]["uit_batch"], 40)
        self.assertIsNone(regels["Leeg"]["uit_batch"])
        self.assertEqual(stuks_uit_batch(recept, zonder), 40)
        self.assertEqual(stuks_uit_batch(recept, met), 41)  # 6000,12 / 143, naar beneden
        zonder.weight_grams = 7000
        self.assertIsNone(stuks_uit_batch(recept, zonder))  # zwaarder dan de batch
        recept.batch_invoer = False
        self.assertIsNone(stuks_uit_batch(recept, met))

    def test_een_product_zonder_eigen_aantal_haalt_het_recept_aantal(self) -> None:
        recept = self._recept(batch=True)
        self._product("Boterkoek", recept, gewicht=143)
        regel = rekenblad_producten(recept)[0]
        self.assertFalse(regel["per_stuk"])
        self.assertEqual((regel["stuks"], regel["gebakken"]), (42, 142.86))

    def test_zelfde_beslissing_als_het_werkvel(self) -> None:
        """Eén product met en één zonder eigen aantal: het scherm volgt plant_hele_batches."""
        from recipes.services.batch_yield import plant_hele_batches

        recept = self._recept(batch=True)
        producten = [
            self._product("Met", recept, gewicht=143, stuks=21),
            self._product("Zonder", recept, gewicht=150),
        ]
        regels = {r["naam"]: r for r in rekenblad_producten(recept)}
        for product in producten:
            verwacht = plant_hele_batches(recept, product)
            self.assertEqual(regels[product.name]["per_stuk"], not verwacht, product.name)
        self.assertEqual([p.hele_batches for p in producten], [True, False])

    def test_variant_met_eigen_batchrecept_zonder_aantal_rekent_per_stuk(self) -> None:
        """Koude blik 6 dec 2026, laag 4: het werkvel telt hem als variant, het scherm nu ook."""
        ouder = self._product("Desembrood", self._recept(batch=True, naam="Desem"), gewicht=800)
        recept = self._recept(batch=True, naam="Half")
        self._product("Desembrood half", recept, gewicht=400, ouder=ouder)
        (regel,) = rekenblad_producten(recept)

        self.assertTrue(regel["per_stuk"])
        self.assertIsNone(regel["stuks"])
        self.assertEqual(regel["gebakken"], 400.0)
        self.assertEqual(regel["uit_batch"], 15)  # 142,86 x 42 / 400

    def test_variant_met_eigen_batchrecept_en_eigen_aantal_plant_hele_batches(self) -> None:
        ouder = self._product("Desembrood", self._recept(batch=True, naam="Desem"), gewicht=800)
        recept = self._recept(batch=True, naam="Half")
        self._product("Desembrood half", recept, gewicht=400, stuks=15, ouder=ouder)
        (regel,) = rekenblad_producten(recept)

        self.assertFalse(regel["per_stuk"])
        self.assertEqual(regel["stuks"], 15)

    def test_telt_als_variant(self) -> None:
        from recipes.services.batch_yield import telt_als_variant

        recept = self._recept(batch=True)
        ouder = self._product("Ouder", recept, gewicht=800)
        leent = self._product("Leent", None, gewicht=400, ouder=ouder)
        eigen = self._product("Eigen recept", recept, gewicht=400, ouder=ouder)
        self.assertFalse(telt_als_variant(ouder, recept))
        self.assertTrue(telt_als_variant(leent, recept))
        self.assertTrue(telt_als_variant(eigen, recept))


class PerStukUitDezeBatchTests(_Basis):
    """COMMIT_R16b: per stuk zegt het blok per product hoeveel stuks er uit de batch gaan."""

    def _per_stuk(self, batch: str | None) -> Recipe:
        recept = self._recept(batch=False, gewicht="80", verlies=15)
        recept.batch_g = Decimal(batch) if batch is not None else None
        recept.save(update_fields=["batch_g"])
        return recept

    def test_per_stuk_elk_product_uit_de_batch_naar_beneden_afgerond(self) -> None:
        recept = self._per_stuk("2000")
        self._product("Croissant", recept, gewicht=80)
        self._product("Mini-croissant", recept, gewicht=30)
        regels = {r["naam"]: r for r in rekenblad_producten(recept)}

        # 2000 / (80 / 0,85) = 21,25 en 2000 / (30 / 0,85) = 56,67: hele stuks, naar beneden.
        self.assertEqual(regels["Croissant"]["uit_batch"], 21)
        self.assertEqual(regels["Mini-croissant"]["uit_batch"], 56)
        self.assertEqual(
            (regels["Croissant"]["gewicht"], regels["Croissant"]["afwegen"]), (80.0, 94.12)
        )
        self.assertEqual(regels["Mini-croissant"]["afwegen"], 35.29)
        self.assertFalse(regels["Croissant"]["per_stuk"])  # alleen bij een recept per batch

    def test_afwegen_is_wat_bereken_voor_een_stuk_afweegt(self) -> None:
        from recipes.services.calc.bereken import Bestelling, bereken

        recept = self._per_stuk("1000")
        product = self._product("Bol", recept, gewicht=7)
        (regel,) = rekenblad_producten(recept)
        verwacht = bereken(recept, Bestelling(product, 1, hele_batches=False)).total_dough_weight
        self.assertEqual(regel["afwegen"], float(verwacht))
        self.assertEqual(regel["afwegen"], 8.24)  # 7 / 0,85
        self.assertEqual(regel["uit_batch"], 121)  # 1000 / 8,24 = 121,4

    def test_product_zonder_gewicht_noemt_geen_stuks(self) -> None:
        recept = self._per_stuk("2000")
        self._product("Zonder gewicht", recept)
        (regel,) = rekenblad_producten(recept)
        self.assertIsNone(regel["uit_batch"])
        self.assertIsNone(regel["afwegen"])

    def test_zonder_batch_of_te_zwaar_geen_stuks(self) -> None:
        recept = self._per_stuk(None)
        self._product("Croissant", recept, gewicht=80)
        self.assertIsNone(rekenblad_producten(recept)[0]["uit_batch"])
        recept.batch_g = Decimal("50")  # lichter dan één stuk deeg (94,12 g)
        self.assertIsNone(rekenblad_producten(recept)[0]["uit_batch"])

    def test_zonder_product_een_lege_lijst(self) -> None:
        self.assertEqual(rekenblad_producten(self._per_stuk("2000")), [])

    def test_per_batch_ongewijzigd_alleen_een_product_per_stuk_krijgt_stuks(self) -> None:
        recept = self._recept(batch=True)  # 142,86 g x 42 = 6000,12 g per batch
        self._product("Met", recept, gewicht=143, stuks=21)
        self._product("Zonder", recept, gewicht=150)
        regels = {r["naam"]: r for r in rekenblad_producten(recept)}
        self.assertIsNone(regels["Met"]["uit_batch"])
        self.assertEqual(regels["Zonder"]["uit_batch"], 40)

    def test_deeg_per_stuk_en_stuks_uit_deeg(self) -> None:
        from recipes.services.rekenblad_producten import deeg_per_stuk, stuks_uit_deeg

        recept = self._per_stuk("1000")
        bol = self._product("Bol", recept, gewicht=7)
        leeg = self._product("Leeg", recept)
        self.assertEqual(deeg_per_stuk(recept, bol), Decimal("8.24"))  # 7 / 0,85
        self.assertIsNone(deeg_per_stuk(recept, leeg))
        self.assertEqual(stuks_uit_deeg(Decimal("1000"), Decimal("8.24")), 121)
        self.assertEqual(stuks_uit_deeg(Decimal("1839.99"), 92.0), 20)  # een haar onder 20
        self.assertIsNone(stuks_uit_deeg(None, 92.0))
        self.assertIsNone(stuks_uit_deeg(Decimal("1000"), None))
        self.assertIsNone(stuks_uit_deeg(Decimal("50"), 92.0))
