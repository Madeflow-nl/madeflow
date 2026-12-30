"""Bestaande opties naar een lijst "Opties" (PLAN_KEUZELIJSTEN COMMIT_02, ADR-0025 Regel 6).

Twee delen: de datamigratie 0091 echt vooruit en terug gedraaid (MigrationExecutor, want na 0092
kan een optie zonder lijst niet meer bestaan), en de terugval in ``ProductOption.save`` voor
schrijvers die nog alleen een product meegeven.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption

VOOR = [("products", "0090_keuzelijst")]
# Na het terugdraaien weer naar de nieuwste products-migratie: daarna lezen de echte modellen
# (met elk later veld, zoals ``kleur`` uit 0093) de tabel.
NA = [("products", "laatste")]


class OptiesNaarLijstMigratieTests(TransactionTestCase):
    def _migreer(self, doel: list[tuple[str, str]]) -> object:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        if doel == NA:
            # Alle leaf-nodes, niet alleen die van deze app: anders blijven migraties van andere apps
            # die van deze app afhangen (zoals products 0098 op recipes 0056) af, en faalt een latere test.
            doel = executor.loader.graph.leaf_nodes()
        executor.migrate(doel)
        return executor.loader.project_state(doel).apps

    def tearDown(self) -> None:
        self._migreer(NA)
        # Niets mag af blijven staan voor de tests hierna (TransactionTestCase deelt de database).
        executor = MigrationExecutor(connection)
        self.assertEqual(executor.migration_plan(executor.loader.graph.leaf_nodes()), [])
        super().tearDown()

    def test_vooruit_en_terug(self) -> None:
        oud = self._migreer(VOOR)
        Tenantm = oud.get_model("core", "Tenant")  # type: ignore[attr-defined]
        P = oud.get_model("products", "Product")  # type: ignore[attr-defined]
        Optie = oud.get_model("products", "ProductOption")  # type: ignore[attr-defined]
        a = Tenantm.objects.create(name="Zaak A", slug="zaak-a")
        b = Tenantm.objects.create(name="Zaak B", slug="zaak-b")
        brood = P.objects.create(tenant=a, name="Brood", sku="K1")
        taart = P.objects.create(tenant=b, name="Taart", sku="K2")
        P.objects.create(tenant=a, name="Zonder opties", sku="K3")
        o1 = Optie.objects.create(product=brood, name="Gesneden", price_adjustment=Decimal("0.5"))
        o2 = Optie.objects.create(product=brood, name="Cadeau")
        o3 = Optie.objects.create(product=taart, name="Kaarsje")

        self._migreer(NA)
        self.assertEqual(Keuzelijst.objects.for_tenant(Tenant.objects.get(pk=a.pk)).count(), 1)
        lijst_a = ProductOption.objects.get(pk=o1.pk).lijst
        self.assertEqual(ProductOption.objects.get(pk=o2.pk).lijst, lijst_a)
        self.assertEqual((lijst_a.naam, lijst_a.tenant_id), ("Opties", a.pk))
        lijst_b = ProductOption.objects.get(pk=o3.pk).lijst
        self.assertEqual(lijst_b.tenant_id, b.pk)
        koppeling = ProductKeuzelijst.objects.get(lijst=lijst_a)
        self.assertEqual(
            (koppeling.product_id, koppeling.min, koppeling.max, koppeling.herhaling_mag),
            (brood.pk, 0, 2, False),
        )
        self.assertEqual(ProductKeuzelijst.objects.get(lijst=lijst_b).max, 1)

        oud = self._migreer(VOOR)
        Optie = oud.get_model("products", "ProductOption")  # type: ignore[attr-defined]
        self.assertFalse(Optie.objects.filter(lijst__isnull=False).exists())
        self.assertFalse(oud.get_model("products", "Keuzelijst").objects.exists())  # type: ignore[attr-defined]


class OptieZonderLijstTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(tenant=self.tenant, name="Brood")

    def test_eerste_optie_maakt_lijst_en_koppeling(self) -> None:
        optie = ProductOption.objects.create(product=self.brood, name="Gesneden")
        self.assertEqual((optie.lijst.naam, optie.lijst.tenant_id), ("Opties", self.tenant.pk))
        koppeling = ProductKeuzelijst.objects.get(product=self.brood)
        self.assertEqual((koppeling.lijst, koppeling.min, koppeling.max), (optie.lijst, 0, 1))

    def test_volgende_optie_in_dezelfde_lijst_en_max_groeit(self) -> None:
        eerste = ProductOption.objects.create(product=self.brood, name="Gesneden")
        tweede = ProductOption.objects.create(product=self.brood, name="Cadeau")
        self.assertEqual(tweede.lijst, eerste.lijst)
        self.assertEqual(ProductKeuzelijst.objects.get(product=self.brood).max, 2)

    def test_opslaan_van_bestaande_optie_maakt_niets_nieuws(self) -> None:
        optie = ProductOption.objects.create(product=self.brood, name="Gesneden")
        optie.name = "Gesneden dik"
        optie.save()
        self.assertEqual(Keuzelijst.objects.for_tenant(self.tenant).count(), 1)

    def test_andere_zaak_krijgt_eigen_lijst(self) -> None:
        ProductOption.objects.create(product=self.brood, name="Gesneden")
        taart = Product.objects.create(tenant=self.other_tenant, name="Taart")
        optie = ProductOption.objects.create(product=taart, name="Kaarsje")
        self.assertEqual(optie.lijst.tenant_id, self.other_tenant.pk)
        self.assertEqual(Keuzelijst.objects.for_tenant(self.tenant).count(), 1)

    def test_keuze_in_gedeelde_lijst_zonder_product(self) -> None:
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        keuze = ProductOption.objects.create(lijst=lijst, name="2 personen", getal=2)
        self.assertIsNone(keuze.product)
        self.assertEqual(keuze.price_adjustment_incl, Decimal("0.00"))
