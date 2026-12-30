"""Tests voor de leveringsregel-edit-service (sourcing C4): netto berekenen + leren."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    Levering,
    Leveringsregel,
    LeveringStatus,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.leveringsregel_edit import (
    bereken_netto,
    corrigeer_regel,
    learn_inhoud,
    set_regel_bio,
    set_regel_inhoud,
    set_regel_soort,
    veld_snapshot,
    verwijder_regel,
)
from sourcing.services.match import normalize_naam
from sourcing.services.pakbon_normalize import canonieke_sleutel


class SetRegelInhoudTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders C4")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)

    def _regel(self, **kwargs: object) -> Leveringsregel:
        defaults: dict[str, object] = {
            "levering": self.levering,
            "ruwe_naam": "Tarwebloem BIO 25kg",
        }
        defaults.update(kwargs)
        return Leveringsregel.objects.create(**defaults)

    def test_weegbaar_zet_netto(self) -> None:
        """12 stuks x 25 kg = 300000 g bevestigd netto."""
        regel = self._regel(hoeveelheid=Decimal("12"), eenheid="stuks")

        set_regel_inhoud(
            regel,
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
            inkoopprijs=None,
            prijs_soort="",
            stuks_per_colli=None,
        )

        regel.refresh_from_db()
        self.assertEqual(regel.netto_gewicht_g, Decimal("300000"))
        self.assertEqual(regel.inhoud_per_stuk, Decimal("25"))
        self.assertEqual(regel.inhoud_eenheid, "kg")

    def test_puur_stuks_geen_netto_prijs_wel(self) -> None:
        """Lege inhoud = puur-stuks -> netto null, maar de stuksprijs wordt wel opgeslagen."""
        regel = self._regel(ruwe_naam="Doos vormpjes", hoeveelheid=Decimal("3"), eenheid="dozen")

        set_regel_inhoud(
            regel,
            inhoud_per_stuk=None,
            inhoud_eenheid="",
            inkoopprijs=Decimal("4.50"),
            prijs_soort="per_stuk",
            stuks_per_colli=None,
        )

        regel.refresh_from_db()
        self.assertIsNone(regel.netto_gewicht_g)
        self.assertEqual(regel.inkoopprijs, Decimal("4.50"))
        self.assertEqual(regel.prijs_soort, "per_stuk")
        self.assertFalse(regel.prijs_incl_btw)  # default excl

    def test_prijs_incl_btw_wordt_opgeslagen(self) -> None:
        """De btw-keuze (incl/excl) wordt vastgelegd; default is excl (False)."""
        regel = self._regel(ruwe_naam="Rozijnen", hoeveelheid=Decimal("2"), eenheid="stuks")

        set_regel_inhoud(
            regel,
            inhoud_per_stuk=None,
            inhoud_eenheid="",
            inkoopprijs=Decimal("56.17"),
            prijs_soort="per_stuk",
            stuks_per_colli=None,
            prijs_incl_btw=True,
        )

        regel.refresh_from_db()
        self.assertTrue(regel.prijs_incl_btw)

    def test_niet_massa_eenheid_geen_verzonnen_gewicht(self) -> None:
        """Een niet-massa inhoud-eenheid (stuks) -> netto null, geen verzonnen gewicht."""
        regel = self._regel(hoeveelheid=Decimal("12"), eenheid="stuks")

        set_regel_inhoud(
            regel,
            inhoud_per_stuk=Decimal("6"),
            inhoud_eenheid="stuks",
            inkoopprijs=None,
            prijs_soort="",
            stuks_per_colli=None,
        )

        regel.refresh_from_db()
        self.assertIsNone(regel.netto_gewicht_g)

    def test_geen_pakbon_hoeveelheid_geen_netto(self) -> None:
        """Zonder pakbon-hoeveelheid is er niets te vermenigvuldigen -> netto null."""
        regel = self._regel(hoeveelheid=None, eenheid="stuks")

        set_regel_inhoud(
            regel,
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
            inkoopprijs=None,
            prijs_soort="",
            stuks_per_colli=None,
        )

        regel.refresh_from_db()
        self.assertIsNone(regel.netto_gewicht_g)

    def test_gewichtseenheid_zonder_getal_is_vangnet_fail_closed(self) -> None:
        """Fail-closed vangnet: kg zonder inhoud-per-stuk -> ValueError, geen mutatie."""
        regel = self._regel(hoeveelheid=Decimal("12"), eenheid="stuks")

        with self.assertRaises(ValueError):
            set_regel_inhoud(
                regel,
                inhoud_per_stuk=None,
                inhoud_eenheid="kg",
                inkoopprijs=None,
                prijs_soort="",
                stuks_per_colli=None,
            )

        regel.refresh_from_db()
        self.assertIsNone(regel.netto_gewicht_g)
        self.assertIsNone(regel.inhoud_per_stuk)
        self.assertEqual(regel.inhoud_eenheid, "")


class LearnInhoudTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders C4b")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="C4 bio bloem")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)

    def test_leert_inhoud_op_alias(self) -> None:
        regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Tarwebloem BIO 25kg",
            ingredient=self.ingredient,
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
        )

        learn_inhoud(regel)

        # learn_inhoud leert sinds C6 op de canonieke sleutel (consistent met learn_alias).
        alias = SupplierIngredientAlias.objects.get(
            supplier=self.supplier, ruwe_naam_norm=canonieke_sleutel("Tarwebloem BIO 25kg")
        )
        self.assertEqual(alias.ingredient, self.ingredient)
        self.assertEqual(alias.inhoud_per_stuk, Decimal("25"))
        self.assertEqual(alias.inhoud_eenheid, "kg")

    def test_leert_niets_zonder_ingredient(self) -> None:
        """Geen ingredient = geen alias-sleutel -> niets geleerd (fail-closed)."""
        regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Onbekend product",
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
        )

        learn_inhoud(regel)

        self.assertFalse(SupplierIngredientAlias.objects.filter(supplier=self.supplier).exists())

    def test_leert_bio_op_alias(self) -> None:
        """De bevestigde bio-status wordt op de alias onthouden (bv. Demeter)."""
        regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Demeter speltbloem",
            ingredient=self.ingredient,
            is_organic=True,
        )

        learn_inhoud(regel)

        alias = SupplierIngredientAlias.objects.get(supplier=self.supplier)
        self.assertTrue(alias.is_organic)


class SetRegelBioTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders C4bio")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)

    def test_zet_bio_aan_en_uit(self) -> None:
        regel = Leveringsregel.objects.create(
            levering=self.levering, ruwe_naam="Demeter speltbloem", is_organic=False
        )

        set_regel_bio(regel, is_organic=True)
        regel.refresh_from_db()
        self.assertTrue(regel.is_organic)

        set_regel_bio(regel, is_organic=False)
        regel.refresh_from_db()
        self.assertFalse(regel.is_organic)


class RegelInKilosTests(MadeFlowTestCase):
    """Een regel waarvan het aantal al kilo's is, mag nooit met de zakinhoud vermenigvuldigen."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud kilo")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)

    def test_set_regel_inhoud_houdt_het_bongewicht(self) -> None:
        # Het pad van de lees-worker: een geleerde alias zet "25 kg per zak" op de regel.
        regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="consumptie Lennox bloem",
            hoeveelheid=Decimal("250"),
            eenheid="kg",
        )

        set_regel_inhoud(
            regel,
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
            inkoopprijs=Decimal("1.45"),
            prijs_soort="per_kg",
            stuks_per_colli=Decimal("10"),
        )

        regel.refresh_from_db()
        self.assertEqual(regel.netto_gewicht_g, Decimal("250000.000"))  # niet 62.500 kg


class CorrigeerRegelTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders C4edit")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)

    def test_corrigeert_naam_aantal_eenheid_en_herberekent_netto(self) -> None:
        regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="1 stuks x 12,5 kg",
            hoeveelheid=Decimal("1"),
            eenheid="stuks",
            inhoud_per_stuk=Decimal("12.5"),
            inhoud_eenheid="kg",
            netto_gewicht_g=Decimal("12500"),
        )

        corrigeer_regel(
            regel,
            ruwe_naam="Tarwebloem BIO 25kg",
            hoeveelheid=Decimal("12"),
            eenheid="stuks",
        )

        regel.refresh_from_db()
        self.assertEqual(regel.ruwe_naam, "Tarwebloem BIO 25kg")
        self.assertEqual(regel.hoeveelheid, Decimal("12"))
        self.assertEqual(regel.eenheid, "stuks")
        self.assertEqual(regel.netto_gewicht_g, Decimal("150000"))  # 12 x 12,5 kg

    def test_verwijdert_alleen_de_regel(self) -> None:
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="C4 edit bloem")
        regel = Leveringsregel.objects.create(
            levering=self.levering, ruwe_naam="Dubbel gelezen", ingredient=ingredient
        )
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=normalize_naam("Dubbel gelezen"),
            ingredient=ingredient,
        )

        verwijder_regel(regel)

        self.assertFalse(Leveringsregel.objects.filter(pk=regel.pk).exists())
        self.assertTrue(SupplierIngredientAlias.objects.filter(supplier=self.supplier).exists())


class BerekenNettoTests(MadeFlowTestCase):
    """De netto-berekening los, want ook de handmatige invoer leunt erop."""

    def test_aantal_maal_inhoud_in_grammen(self) -> None:
        self.assertEqual(bereken_netto(Decimal("4"), Decimal("25"), "kg"), Decimal("100000.000"))

    def test_lege_eenheid_levert_geen_gewicht(self) -> None:
        """Puur-stuks: nooit terugvallen op grammen."""
        self.assertIsNone(bereken_netto(Decimal("4"), Decimal("25"), ""))

    def test_aantal_in_kilos_is_zelf_het_netto(self) -> None:
        # Landgoud factureert "250 kg | Lennox bloem in 10 x 25 kg zak": het aantal is al
        # het gewicht. Zonder deze regel werd het 250 x 10 x 25 = 62.500 kg.
        self.assertEqual(
            bereken_netto(Decimal("250"), Decimal("25"), "kg", Decimal("10"), regel_eenheid="kg"),
            Decimal("250000.000"),
        )
        # Ook zonder verpakkingsgegevens, en een aantal van nul levert niets op.
        self.assertEqual(
            bereken_netto(Decimal("75"), None, "", regel_eenheid="kg"), Decimal("75000.000")
        )
        self.assertIsNone(bereken_netto(Decimal("0"), Decimal("25"), "kg", regel_eenheid="kg"))
        # Een bon-eenheid die geen gewicht is (zak, doos) rekent zoals altijd.
        self.assertEqual(
            bereken_netto(Decimal("10"), Decimal("25"), "kg", regel_eenheid="zak"),
            Decimal("250000.000"),
        )

    def test_niet_massa_eenheid_levert_geen_gewicht(self) -> None:
        self.assertIsNone(bereken_netto(Decimal("4"), Decimal("25"), "stuks"))

    def test_gewichtseenheid_zonder_getal_is_incoherent(self) -> None:
        with self.assertRaises(ValueError):
            bereken_netto(Decimal("4"), None, "kg")

    def test_zonder_hoeveelheid_valt_er_niets_te_vermenigvuldigen(self) -> None:
        self.assertIsNone(bereken_netto(None, Decimal("25"), "kg"))

    def test_stuks_per_colli_telt_mee(self) -> None:
        # 10 doos x 6 pakken x 1 liter = 60 liter = 60000 g (l-naar-g-conventie).
        self.assertEqual(
            bereken_netto(Decimal("10"), Decimal("1"), "l", Decimal("6")),
            Decimal("60000.000"),
        )

    def test_zonder_stuks_per_colli_blijft_het_oude_gedrag(self) -> None:
        # Regressie: een bon die dat niveau niet vermeldt rekent precies als voorheen.
        self.assertEqual(
            bereken_netto(Decimal("4"), Decimal("25"), "kg"),
            bereken_netto(Decimal("4"), Decimal("25"), "kg", None),
        )

    def test_stuks_per_colli_nul_rekent_als_een(self) -> None:
        # Nooit stil op nul: dat zou een levering uit de massabalans laten verdwijnen.
        self.assertEqual(
            bereken_netto(Decimal("4"), Decimal("25"), "kg", Decimal("0")),
            Decimal("100000.000"),
        )


class VeldSnapshotTests(MadeFlowTestCase):
    """De momentopname waarmee de views hun voor/na-delta bouwen."""

    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Scharrelei")
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=Supplier.objects.create(tenant=self.tenant, name="BD-Totaal snapshot"),
        )
        self.regel = Leveringsregel.objects.create(
            levering=levering,
            ruwe_naam="Eieren 90 st",
            hoeveelheid=Decimal("1"),
            eenheid="doos",
            inkoopprijs=Decimal("82.88"),
        )

    def test_snapshot_geeft_de_gevraagde_velden_ruw_terug(self) -> None:
        snapshot = veld_snapshot(self.regel, ("ruwe_naam", "hoeveelheid", "inkoopprijs"))

        self.assertEqual(
            snapshot,
            {
                "ruwe_naam": "Eieren 90 st",
                "hoeveelheid": Decimal("1.000"),
                "inkoopprijs": Decimal("82.88"),
            },
        )

    def test_snapshot_bevriest_de_waarden_voor_de_mutatie(self) -> None:
        # De edit-services muteren in place: de momentopname mag niet meeschuiven.
        voor = veld_snapshot(self.regel, ("ruwe_naam",))
        corrigeer_regel(
            self.regel, ruwe_naam="Scharreleieren", hoeveelheid=Decimal("1"), eenheid="doos"
        )

        self.assertEqual(voor, {"ruwe_naam": "Eieren 90 st"})
        self.assertEqual(self.regel.ruwe_naam, "Scharreleieren")

    def test_snapshot_van_een_lege_koppeling_is_none(self) -> None:
        self.assertEqual(veld_snapshot(self.regel, ("ingredient",)), {"ingredient": None})

    def test_snapshot_van_een_koppeling_draagt_het_ingredient(self) -> None:
        # Als string in de audit-log wordt dit de naam, niet een id.
        self.regel.ingredient = self.ingredient
        self.regel.save(update_fields=["ingredient"])

        self.assertEqual(
            veld_snapshot(self.regel, ("ingredient",)), {"ingredient": self.ingredient}
        )
        self.assertEqual(str(self.ingredient), "Scharrelei")


class SetRegelSoortTests(MadeFlowTestCase):
    """De bakker markeert een regel als kostenregel (of zet hem terug op product)."""

    def setUp(self) -> None:
        super().setUp()
        self.levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=Supplier.objects.create(tenant=self.tenant, name="BD-Totaal soortservice"),
        )
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Bezorgbijdrage",
            hoeveelheid=Decimal("1"),
            eenheid="stuks",
        )

    def test_soort_zetten_en_terugzetten(self) -> None:
        set_regel_soort(self.regel, regel_soort="kosten")
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.regel_soort, "kosten")

        set_regel_soort(self.regel, regel_soort="product")
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.regel_soort, "product")

    def test_onbekende_soort_is_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            set_regel_soort(self.regel, regel_soort="statiegeld")

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.regel_soort, "product")

    def test_bevestigde_levering_wordt_niet_aangepast(self) -> None:
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["status"])
        self.regel.refresh_from_db()

        with self.assertRaises(ValueError):
            set_regel_soort(self.regel, regel_soort="kosten")

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.regel_soort, "product")
