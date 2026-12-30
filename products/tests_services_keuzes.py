"""Centrale bron keuzes_voor, keuzes_op_ids en valideer_keuzes (PLAN_KEUZELIJSTEN COMMIT_03)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import TwoTenantTestCase
from products.models import (
    Keuzelijst,
    PriceCategory,
    Product,
    ProductKeuzelijst,
    ProductOption,
    ProductOptionPrice,
)
from products.services.keuzes import (
    KeuzeFout,
    horen_bij,
    keuzelijsten_json,
    keuzes_op_ids,
    keuzes_voor,
    valideer_keuzes,
)


class KeuzesServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(tenant=self.tenant, name="IJs 2 bollen")
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken A")
        self.pistache = ProductOption.objects.create(lijst=self.smaken, name="Pistache")
        self.mango = ProductOption.objects.create(
            lijst=self.smaken, name="Mango", price_adjustment=Decimal("0.50")
        )
        self.extra = Keuzelijst.objects.create(tenant=self.tenant, naam="Extra B")
        self.slagroom = ProductOption.objects.create(
            lijst=self.extra, name="Slagroom", price_adjustment=Decimal("0.80")
        )
        self._koppel(self.ijs, self.smaken, min=2, max=2, herhaling_mag=True, volgorde=1)
        self._koppel(self.ijs, self.extra, min=0, max=1, volgorde=2)

    def _koppel(self, product: Product, lijst: Keuzelijst, **kw: object) -> ProductKeuzelijst:
        return ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=product, lijst=lijst, **kw
        )

    def _valideer(
        self, gekozen: list[tuple[int, int]], *, balie: bool = False
    ) -> list[tuple[str, int]]:
        uit = valideer_keuzes(self.ijs, self.price_category, gekozen, balie=balie)
        return [(g.optie.name, g.aantal) for g in uit]

    # keuzes_voor ---------------------------------------------------------------

    def test_lijsten_in_koppelvolgorde_met_keuzes(self) -> None:
        lijsten = keuzes_voor([self.ijs], self.price_category)[self.ijs.pk]
        self.assertEqual([lijst.naam for lijst in lijsten], ["Smaken A", "Extra B"])
        self.assertEqual([k.optie.name for k in lijsten[0].keuzes], ["Mango", "Pistache"])
        self.assertEqual(lijsten[0].keuzes[0].meerprijs, Decimal("0.50"))

    def test_variant_ziet_lijsten_van_hoofdproduct(self) -> None:
        variant = Product.objects.create(tenant=self.tenant, name="IJs groot", parent=self.ijs)
        lijsten = keuzes_voor([variant], self.price_category)[variant.pk]
        self.assertEqual(len(lijsten), 2)

    def test_prijs_per_categorie_en_uitgezet(self) -> None:
        horeca = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca")
        ProductOptionPrice.objects.create(
            option=self.mango, category=horeca, price_adjustment=Decimal("0.30")
        )
        ProductOptionPrice.objects.create(option=self.slagroom, category=horeca, is_available=False)
        lijsten = keuzes_voor([self.ijs], horeca)[self.ijs.pk]
        self.assertEqual(lijsten[0].keuzes[0].meerprijs, Decimal("0.30"))
        self.assertEqual(lijsten[1].keuzes, ())

    def test_inactieve_keuze_valt_weg(self) -> None:
        self.mango.is_active = False
        self.mango.save()
        lijsten = keuzes_voor([self.ijs], self.price_category)[self.ijs.pk]
        self.assertEqual([k.optie.name for k in lijsten[0].keuzes], ["Pistache"])

    def test_vast_aantal_queries(self) -> None:
        producten = [self.ijs]
        for i in range(20):
            p = Product.objects.create(tenant=self.tenant, name=f"IJs {i}")
            self._koppel(p, self.smaken, max=3)
            producten.append(p)
        with self.assertNumQueries(3):
            uit = keuzes_voor(producten, self.price_category)
        self.assertEqual(len(uit), 21)

    def test_product_zonder_lijsten(self) -> None:
        kaal = Product.objects.create(tenant=self.tenant, name="Koffie")
        self.assertEqual(keuzes_voor([kaal], self.price_category)[kaal.pk], [])

    # keuzes_op_ids -------------------------------------------------------------

    def test_op_ids_alleen_via_koppeling(self) -> None:
        los = Keuzelijst.objects.create(tenant=self.tenant, naam="Niet gekoppeld")
        vreemd = ProductOption.objects.create(lijst=los, name="Los")
        ids = [self.pistache.pk, vreemd.pk]
        self.assertEqual(keuzes_op_ids(self.tenant, self.ijs, ids), [self.pistache])

    def test_op_ids_andere_zaak_valt_weg(self) -> None:
        self.assertEqual(keuzes_op_ids(self.other_tenant, self.ijs, [self.pistache.pk]), [])

    def test_horen_bij_via_koppeling(self) -> None:
        los = Keuzelijst.objects.create(tenant=self.tenant, naam="Los")
        vreemd = ProductOption.objects.create(lijst=los, name="Los")
        self.assertTrue(horen_bij(self.ijs, [self.pistache, self.slagroom]))
        self.assertFalse(horen_bij(self.ijs, [self.pistache, vreemd]))

    def test_horen_bij_eigen_optie_zonder_query(self) -> None:
        eigen = ProductOption.objects.create(product=self.ijs, name="Hoorntje")
        with self.assertNumQueries(0):
            self.assertTrue(horen_bij(self.ijs, [eigen]))

    def test_keuzelijsten_json_voor_het_keuzeblad(self) -> None:
        lijsten = keuzes_voor([self.ijs], self.price_category)[self.ijs.pk]
        smaken = keuzelijsten_json(lijsten, Decimal("0.09"))[0]
        self.assertEqual((smaken["min"], smaken["max"], smaken["herhaling"]), (2, 2, True))
        self.assertEqual(smaken["keuzes"][0]["meerprijs_incl"], "0.55")

    # valideer_keuzes -----------------------------------------------------------

    def test_geldige_set_met_herhaling(self) -> None:
        self.assertEqual(self._valideer([(self.pistache.pk, 2)]), [("Pistache", 2)])

    def test_onder_min_geweigerd(self) -> None:
        with self.assertRaisesMessage(KeuzeFout, "minstens 2"):
            self._valideer([(self.pistache.pk, 1)])

    def test_boven_max_geweigerd(self) -> None:
        with self.assertRaisesMessage(KeuzeFout, "hoogstens 2"):
            self._valideer([(self.pistache.pk, 2), (self.mango.pk, 1)])

    def test_herhaling_zonder_toestemming_geweigerd(self) -> None:
        ProductKeuzelijst.objects.filter(lijst=self.extra).update(max=2)
        with self.assertRaisesMessage(KeuzeFout, "maar één keer"):
            self._valideer([(self.pistache.pk, 2), (self.slagroom.pk, 2)])

    def test_keuze_uit_niet_gekoppelde_lijst_geweigerd(self) -> None:
        los = Keuzelijst.objects.create(tenant=self.tenant, naam="Los")
        vreemd = ProductOption.objects.create(lijst=los, name="Los")
        with self.assertRaises(KeuzeFout):
            self._valideer([(self.pistache.pk, 2), (vreemd.pk, 1)])

    def test_keuze_van_andere_zaak_geweigerd(self) -> None:
        lijst_b = Keuzelijst.objects.create(tenant=self.other_tenant, naam="Smaken B")
        keuze_b = ProductOption.objects.create(lijst=lijst_b, name="Citroen")
        with self.assertRaises(KeuzeFout):
            self._valideer([(self.pistache.pk, 2), (keuze_b.pk, 1)])

    def test_uitgezette_keuze_geweigerd(self) -> None:
        self.mango.is_active = False
        self.mango.save()
        with self.assertRaises(KeuzeFout):
            self._valideer([(self.mango.pk, 2)])

    def test_aantal_nul_geweigerd(self) -> None:
        with self.assertRaises(KeuzeFout):
            self._valideer([(self.pistache.pk, 0)])

    def test_product_zonder_lijsten_met_gekozen_id_geweigerd(self) -> None:
        kaal = Product.objects.create(tenant=self.tenant, name="Koffie")
        with self.assertRaises(KeuzeFout):
            valideer_keuzes(kaal, self.price_category, [(self.pistache.pk, 1)])

    def test_verplichte_lijst_met_een_keuze_vanzelf_gekozen(self) -> None:
        coupe = Product.objects.create(tenant=self.tenant, name="Coupe")
        personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        een = ProductOption.objects.create(lijst=personen, name="1 persoon", getal=1)
        self._koppel(coupe, personen, min=1, max=1)
        uit = valideer_keuzes(coupe, self.price_category, [])
        self.assertEqual([(g.optie, g.aantal) for g in uit], [(een, 1)])

    def test_balie_slaat_niet_aan_balie_lijst_over(self) -> None:
        ProductKeuzelijst.objects.filter(lijst=self.smaken).update(niet_aan_balie=True)
        self.assertEqual(self._valideer([], balie=True), [])
        with self.assertRaises(KeuzeFout):
            self._valideer([])
