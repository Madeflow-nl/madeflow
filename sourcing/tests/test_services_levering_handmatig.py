"""Tests voor het met de hand invoeren van een levering (geen pakbon)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    BonControleStatus,
    Levering,
    LeveringBron,
    LeveringStatus,
    Supplier,
)
from sourcing.services.levering_bevestigen import bevestig_levering
from sourcing.services.levering_handmatig import (
    HandmatigeLeveringError,
    HandmatigeRegel,
    bepaal_supplier,
    maak_handmatige_levering,
    supplier_op_naam,
)
from sourcing.services.massabalans import compute_massabalans


class MaakHandmatigeLeveringTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        # Speltbloem en Roggemeel komen uit de seed-migratie (recipes/0002); geen
        # tweede definitie ernaast maken.
        self.speltbloem = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")
        self.speltbloem.is_organic = True
        self.speltbloem.save(update_fields=["is_organic"])
        self.vandaag = self.FIXED_NOW.date()

    def _regel(self, **overrides: object) -> HandmatigeRegel:
        velden: dict[str, object] = {
            "ingredient_id": self.speltbloem.pk,
            "hoeveelheid": Decimal("4"),
            "eenheid": "zak",
            "inhoud_per_stuk": Decimal("25"),
            "inhoud_eenheid": "kg",
        }
        velden.update(overrides)
        return HandmatigeRegel(**velden)  # type: ignore[arg-type]

    def test_handmatige_levering_is_meteen_bevestigd_en_telt_dus_mee(self) -> None:
        """Er valt geen AI-lezing te controleren, dus de levering staat direct in de balans."""
        levering = maak_handmatige_levering(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag,
            regels=[self._regel()],
        )

        self.assertEqual(levering.status, LeveringStatus.BEVESTIGD)
        self.assertEqual(levering.bron, LeveringBron.HAND)
        self.assertEqual(levering.leveringsdatum, self.vandaag)
        self.assertFalse(levering.foto)

    def test_als_concept_telt_pas_mee_na_bevestigen(self) -> None:
        """Besluit 2a: via de agent een concept, dat langs bevestig_levering moet."""
        levering = maak_handmatige_levering(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag,
            regels=[self._regel()],
            als_concept=True,
        )

        self.assertEqual(levering.status, LeveringStatus.CONCEPT)
        self.assertEqual(levering.controle_status, BonControleStatus.GEEN_PRIJZEN)
        self.assertEqual(self._ingekocht_g(), Decimal("0"))

        bevestig_levering(levering, actor=None)

        self.assertEqual(self._ingekocht_g(), Decimal("100000"))

    def _ingekocht_g(self) -> Decimal:
        regels = compute_massabalans(self.tenant, self.vandaag, self.vandaag)
        return sum(
            (r.ingekocht_g for r in regels if r.ingredient_id == self.speltbloem.pk), Decimal("0")
        )

    def test_regel_is_meteen_gekoppeld_en_erft_bio_van_het_ingredient(self) -> None:
        """Geen open taak in de wachtrij, en bio komt uit het ingredient (geen gok per regel)."""
        levering = maak_handmatige_levering(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag,
            regels=[self._regel()],
        )

        regel = levering.regels.get()
        self.assertEqual(regel.ingredient, self.speltbloem)
        self.assertEqual(regel.ruwe_naam, "Speltbloem")
        self.assertTrue(regel.is_organic)

    def test_netto_gewicht_volgt_uit_aantal_maal_inhoud(self) -> None:
        """4 zak van 25 kg is 100 kg, in grammen zoals de massabalans rekent."""
        levering = maak_handmatige_levering(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag,
            regels=[self._regel()],
        )

        self.assertEqual(levering.regels.get().netto_gewicht_g, Decimal("100000.000"))

    def test_zonder_inhoud_per_stuk_blijft_netto_leeg(self) -> None:
        """Geen inhoud opgegeven betekent geen verzonnen gewicht."""
        levering = maak_handmatige_levering(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag,
            regels=[self._regel(inhoud_per_stuk=None, inhoud_eenheid="")],
        )

        self.assertIsNone(levering.regels.get().netto_gewicht_g)

    def test_meerdere_regels_houden_hun_volgorde(self) -> None:
        rogge = Ingredient.objects.get(tenant=self.tenant, name="Roggemeel")

        levering = maak_handmatige_levering(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag,
            regels=[self._regel(), self._regel(ingredient_id=rogge.pk)],
        )

        namen = list(levering.regels.order_by("display_order").values_list("ruwe_naam", flat=True))
        self.assertEqual(namen, ["Speltbloem", "Roggemeel"])

    def test_lege_regellijst_levert_geen_levering(self) -> None:
        with self.assertRaises(HandmatigeLeveringError):
            maak_handmatige_levering(
                tenant=self.tenant,
                supplier=self.supplier,
                leveringsdatum=self.vandaag,
                regels=[],
            )

        self.assertFalse(Levering.objects.exists())

    def test_ingredient_van_een_andere_tenant_laat_niets_achter(self) -> None:
        """Fail-closed: bij een onbekend ingredient ontstaat er geen halve levering."""
        andere_tenant = Tenant.objects.create(name="Andere bakker", slug="andere-bakker")
        vreemd = Ingredient.objects.create(tenant=andere_tenant, name="Vreemde bloem")

        with self.assertRaises(HandmatigeLeveringError):
            maak_handmatige_levering(
                tenant=self.tenant,
                supplier=self.supplier,
                leveringsdatum=self.vandaag,
                regels=[self._regel(ingredient_id=vreemd.pk)],
            )

        self.assertFalse(Levering.objects.exists())

    def test_hoeveelheid_nul_wordt_geweigerd(self) -> None:
        with self.assertRaises(HandmatigeLeveringError):
            maak_handmatige_levering(
                tenant=self.tenant,
                supplier=self.supplier,
                leveringsdatum=self.vandaag,
                regels=[self._regel(hoeveelheid=Decimal("0"))],
            )

        self.assertFalse(Levering.objects.exists())

    def test_gewichtseenheid_zonder_getal_is_een_halve_staat(self) -> None:
        """Vangnet achter de buitendeur: kg zonder inhoud levert nooit stil netto=leeg op."""
        with self.assertRaises(HandmatigeLeveringError):
            maak_handmatige_levering(
                tenant=self.tenant,
                supplier=self.supplier,
                leveringsdatum=self.vandaag,
                regels=[self._regel(inhoud_per_stuk=None, inhoud_eenheid="kg")],
            )

        self.assertFalse(Levering.objects.exists())

    def test_leverancier_van_een_andere_tenant_wordt_geweigerd(self) -> None:
        andere_tenant = Tenant.objects.create(name="Andere bakker", slug="andere-bakker-2")
        vreemde_supplier = Supplier.objects.create(tenant=andere_tenant, name="Vreemd")

        with self.assertRaises(HandmatigeLeveringError):
            maak_handmatige_levering(
                tenant=self.tenant,
                supplier=vreemde_supplier,
                leveringsdatum=self.vandaag,
                regels=[self._regel()],
            )

        self.assertFalse(Levering.objects.exists())

    def test_datum_in_het_verleden_blijft_staan(self) -> None:
        """Terugwerkend invoeren mag: de datum die je geeft is de datum die telt."""
        vorige_week = self.vandaag - timedelta(days=7)

        levering = maak_handmatige_levering(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=vorige_week,
            regels=[self._regel()],
        )

        self.assertEqual(levering.leveringsdatum, vorige_week)


class BepaalSupplierTests(MadeFlowTestCase):
    def test_bestaande_leverancier_op_id(self) -> None:
        supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders")

        gevonden = bepaal_supplier(self.tenant, supplier_id=supplier.pk, naam="")

        self.assertEqual(gevonden, supplier)

    def test_leverancier_van_andere_tenant_is_onbekend(self) -> None:
        andere_tenant = Tenant.objects.create(name="Andere bakker", slug="andere-bakker-3")
        vreemd = Supplier.objects.create(tenant=andere_tenant, name="Vreemd")

        with self.assertRaises(HandmatigeLeveringError):
            bepaal_supplier(self.tenant, supplier_id=vreemd.pk, naam="")

    def test_nieuwe_naam_maakt_een_leverancier(self) -> None:
        supplier = bepaal_supplier(self.tenant, supplier_id=None, naam="  Landgoud ")

        self.assertEqual(supplier.name, "Landgoud")
        self.assertEqual(supplier.tenant, self.tenant)

    def test_bestaande_naam_maakt_geen_tweede_record(self) -> None:
        bestaand = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

        gevonden = bepaal_supplier(self.tenant, supplier_id=None, naam="landgoud")

        self.assertEqual(gevonden, bestaand)
        self.assertEqual(Supplier.objects.filter(tenant=self.tenant).count(), 1)

    def test_zonder_id_en_zonder_naam_geen_leverancier(self) -> None:
        with self.assertRaises(HandmatigeLeveringError):
            bepaal_supplier(self.tenant, supplier_id=None, naam="   ")


class SupplierOpNaamTests(MadeFlowTestCase):
    """De gedeelde leverancier-lookup: hoofdletters mogen geen tweede molen maken."""

    def test_nieuwe_naam_maakt_een_leverancier(self) -> None:
        supplier = supplier_op_naam(self.tenant, " Landgoud ")

        self.assertEqual(supplier.name, "Landgoud")
        self.assertEqual(supplier.tenant, self.tenant)

    def test_andere_schrijfwijze_vindt_dezelfde_leverancier(self) -> None:
        bestaand = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

        gevonden = supplier_op_naam(self.tenant, "LANDGOUD")

        self.assertEqual(gevonden, bestaand)
        self.assertEqual(Supplier.objects.filter(tenant=self.tenant).count(), 1)

    def test_andere_tenant_krijgt_een_eigen_leverancier(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-op-naam")
        Supplier.objects.create(tenant=andere, name="Landgoud")

        gevonden = supplier_op_naam(self.tenant, "Landgoud")

        self.assertEqual(gevonden.tenant, self.tenant)
