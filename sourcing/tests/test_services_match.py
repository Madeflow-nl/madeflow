"""Tests voor de match-service (sourcing C5)."""

from __future__ import annotations

from datetime import date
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
from sourcing.services.massabalans import _ingekocht_per_ingredient
from sourcing.services.match import (
    PRIJS_AFWIJKING_DREMPEL,
    apply_matches,
    learn_alias,
    learn_prijzen,
    match_regel,
    normalize_naam,
    prijs_afwijking,
    prijs_hints_voor_regels,
    suggesties_voor_regels,
)
from sourcing.services.pakbon_controle_opslag import controleer_levering
from sourcing.services.pakbon_normalize import canonieke_sleutel


class NormalizeTests(MadeFlowTestCase):
    def test_normalize_lowercases_and_strips_whitespace(self) -> None:
        self.assertEqual(normalize_naam("  Tarwebloem  T65 "), "tarwebloemt65")


class MatchRegelTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba C5")
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="C5 bio bloem", is_organic=True
        )

    def _regel(self, ruwe_naam: str) -> Leveringsregel:
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        return Leveringsregel.objects.create(levering=levering, ruwe_naam=ruwe_naam)

    def test_alias_match(self) -> None:
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=normalize_naam("Tarwebloem T65"),
            ingredient=self.ingredient,
        )
        regel = self._regel("tarwebloem  t65")  # andere spelling/spaties

        self.assertEqual(match_regel(regel), self.ingredient)

    def test_naam_exact_is_geen_sterke_match(self) -> None:
        """Een toevallig gelijke naam (zonder geleerde alias) koppelt NIET automatisch."""
        regel = self._regel("c5 bio bloem")  # iexact op ingredient.name, maar geen alias

        self.assertIsNone(match_regel(regel))

    def test_no_match_returns_none(self) -> None:
        regel = self._regel("onbekend product xyz")

        self.assertIsNone(match_regel(regel))

    def test_alias_is_per_supplier(self) -> None:
        """Een alias van leverancier A geldt niet voor leverancier B."""
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=normalize_naam("T65"),
            ingredient=self.ingredient,
        )
        other = Supplier.objects.create(tenant=self.tenant, name="Andere C5")
        levering = Levering.objects.create(tenant=self.tenant, supplier=other)
        regel = Leveringsregel.objects.create(levering=levering, ruwe_naam="T65")

        self.assertIsNone(match_regel(regel))


class ApplyAndLearnTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba C5b")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="C5b bloem")

    def test_apply_matches_sets_ingredient(self) -> None:
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=normalize_naam("Bloem"),
            ingredient=self.ingredient,
        )
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        Leveringsregel.objects.create(levering=levering, ruwe_naam="Bloem")

        matched = apply_matches(levering)

        self.assertEqual(matched, 1)
        self.assertEqual(levering.regels.get().ingredient, self.ingredient)

    def test_learn_alias_then_match(self) -> None:
        """learn_alias legt de koppeling vast; een nieuwe regel matcht daarna automatisch."""
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        regel = Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Speciale bloem", ingredient=self.ingredient
        )

        learn_alias(regel)

        nieuwe_regel = Leveringsregel.objects.create(
            levering=Levering.objects.create(tenant=self.tenant, supplier=self.supplier),
            ruwe_naam="speciale  bloem",
        )
        self.assertEqual(match_regel(nieuwe_regel), self.ingredient)


class PrefillGeleerdeInhoudTests(MadeFlowTestCase):
    """C5: een geleerde inhoud-per-stuk wordt automatisch voorgezet op een nieuwe regel."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders C5")
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="C5 bio tarwebloem", is_organic=True
        )

    def _alias(
        self, supplier: Supplier, ruwe_naam: str, **inhoud: object
    ) -> SupplierIngredientAlias:
        return SupplierIngredientAlias.objects.create(
            supplier=supplier,
            ruwe_naam_norm=normalize_naam(ruwe_naam),
            ingredient=self.ingredient,
            **inhoud,
        )

    def test_tweede_levering_zet_inhoud_en_netto_voor(self) -> None:
        """Geleerde 25 kg/stuk -> 2e levering (12 stuks) krijgt inhoud + netto 300000 g automatisch."""
        self._alias(
            self.supplier,
            "Tarwebloem BIO 25kg",
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
        )
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        regel = Leveringsregel.objects.create(
            levering=levering,
            ruwe_naam="Tarwebloem BIO 25kg",
            hoeveelheid=Decimal("12"),
            eenheid="stuks",
        )

        matched = apply_matches(levering)

        self.assertEqual(matched, 1)
        regel.refresh_from_db()
        self.assertEqual(regel.ingredient, self.ingredient)
        self.assertEqual(regel.inhoud_per_stuk, Decimal("25"))
        self.assertEqual(regel.inhoud_eenheid, "kg")
        self.assertEqual(regel.netto_gewicht_g, Decimal("300000"))

    def test_naam_exact_zonder_alias_koppelt_niet(self) -> None:
        """Zonder geleerde alias koppelt een naam-exacte regel niet automatisch (alleen suggestie)."""
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        regel = Leveringsregel.objects.create(
            levering=levering,
            ruwe_naam="C5 bio tarwebloem",  # iexact op ingredient.name, geen alias
            hoeveelheid=Decimal("12"),
            eenheid="stuks",
        )

        matched = apply_matches(levering)

        self.assertEqual(matched, 0)
        regel.refresh_from_db()
        self.assertIsNone(regel.ingredient)
        # ...maar het is wél een zichtbare suggestie voor de bakker.
        self.assertEqual(suggesties_voor_regels(levering), {regel.pk: self.ingredient})

    def test_geleerde_inhoud_lekt_niet_van_leverancier_a_naar_b(self) -> None:
        """Alias is per leverancier: A's geleerde 25 kg mag B's regel geen netto geven."""
        self._alias(
            self.supplier,  # leverancier A
            "Tarwebloem BIO 25kg",
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
        )
        supplier_b = Supplier.objects.create(tenant=self.tenant, name="Andere leverancier C5")
        # B heeft z'n eigen geleerde alias (zonder inhoud) naar hetzelfde ingredient.
        self._alias(supplier_b, "Tarwebloem BIO 25kg")
        levering_b = Levering.objects.create(tenant=self.tenant, supplier=supplier_b)
        regel_b = Leveringsregel.objects.create(
            levering=levering_b,
            ruwe_naam="Tarwebloem BIO 25kg",
            hoeveelheid=Decimal("12"),
            eenheid="stuks",
        )

        apply_matches(levering_b)

        regel_b.refresh_from_db()
        self.assertEqual(regel_b.ingredient, self.ingredient)  # gekoppeld via B's eigen alias
        self.assertIsNone(regel_b.netto_gewicht_g)  # maar GEEN netto van A

    def test_geleerde_bio_wordt_voorgezet(self) -> None:
        """Alias met geleerde bio (bv. Demeter) -> nieuwe regel krijgt is_organic voorgezet."""
        self._alias(self.supplier, "Demeter speltbloem", is_organic=True)
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        regel = Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Demeter speltbloem", is_organic=False
        )

        apply_matches(levering)

        regel.refresh_from_db()
        self.assertTrue(regel.is_organic)

    def test_alias_bio_uit_zet_ai_bio_niet_af(self) -> None:
        """Een alias zonder geleerde bio mag een AI-True niet afzetten (alleen prefill-True)."""
        self._alias(self.supplier, "Tarwebloem BIO 25kg", is_organic=False)
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        regel = Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Tarwebloem BIO 25kg", is_organic=True
        )

        apply_matches(levering)

        regel.refresh_from_db()
        self.assertTrue(regel.is_organic)

    def test_voorgezet_netto_telt_pas_in_massabalans_na_bevestigen(self) -> None:
        """De gate blijft: een concept-levering met voorgezet netto telt niet; bevestigd wel."""
        start, end = date(2026, 5, 1), date(2026, 5, 31)
        self._alias(
            self.supplier,
            "Tarwebloem BIO 25kg",
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
        )
        levering = Levering.objects.create(
            tenant=self.tenant, supplier=self.supplier, leveringsdatum=date(2026, 5, 6)
        )
        Leveringsregel.objects.create(
            levering=levering,
            ruwe_naam="Tarwebloem BIO 25kg",
            hoeveelheid=Decimal("12"),
            eenheid="stuks",
        )

        apply_matches(levering)  # zet netto voor, levering blijft concept

        ingekocht_concept, _, _ = _ingekocht_per_ingredient(self.tenant, start, end)
        self.assertNotIn(self.ingredient.id, ingekocht_concept)  # concept telt niet

        levering.status = LeveringStatus.BEVESTIGD
        levering.save(update_fields=["status"])
        ingekocht_bevestigd, _, _ = _ingekocht_per_ingredient(self.tenant, start, end)
        self.assertEqual(ingekocht_bevestigd[self.ingredient.id], Decimal("300000"))


class CanoniekeSleutelTests(MadeFlowTestCase):
    def test_stript_bio_en_maat(self) -> None:
        self.assertEqual(canonieke_sleutel("Tarwebloem BIO 25kg"), "tarwebloem")

    def test_variaties_geven_zelfde_sleutel(self) -> None:
        self.assertEqual(
            canonieke_sleutel("Tarwebloem BIO 25kg"),
            canonieke_sleutel("tarwebloem"),
        )

    def test_eieren_en_bloem_verschillen(self) -> None:
        self.assertNotEqual(
            canonieke_sleutel("Bio eieren 30 st"),
            canonieke_sleutel("Tarwebloem"),
        )


class EierenMatchtGeenBloemTests(MadeFlowTestCase):
    """Veiligheid: een geleerde bloem-alias mag een eieren-regel nooit koppelen."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Graan C4")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem")
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=canonieke_sleutel("Tarwebloem"),
            ingredient=self.bloem,
        )

    def test_eieren_koppelt_niet_aan_bloem_alias(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        regel = Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Eieren", hoeveelheid=Decimal("30"), eenheid="stuks"
        )

        matched = apply_matches(levering)

        self.assertEqual(matched, 0)
        regel.refresh_from_db()
        self.assertIsNone(regel.ingredient)


class KostenEnEmballageBuitenHetKoppelwerkTests(MadeFlowTestCase):
    """Een rolcontainer, krat of bezorgbijdrage is geen ingredient en doet niet mee."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal kosten")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Veilingkrat groot")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)

    def _regel(self, **velden: object) -> Leveringsregel:
        basis: dict[str, object] = {
            "levering": self.levering,
            "ruwe_naam": "Veilingkrat groot",
            "hoeveelheid": Decimal("7"),
            "eenheid": "stuks",
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def test_apply_matches_slaat_een_kostenregel_over(self) -> None:
        # De alias bestaat, maar een kostenregel hoort niet aan een ingredient te hangen.
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=canonieke_sleutel("Veilingkrat groot"),
            ingredient=self.ingredient,
        )
        regel = self._regel(regel_soort="emballage")

        gekoppeld = apply_matches(self.levering)

        regel.refresh_from_db()
        self.assertEqual(gekoppeld, 0)
        self.assertIsNone(regel.ingredient_id)

    def test_suggesties_slaan_een_kostenregel_over(self) -> None:
        regel = self._regel(regel_soort="kosten")

        self.assertEqual(suggesties_voor_regels(self.levering), {})
        self.assertIsNone(regel.ingredient_id)

    def test_learn_alias_leert_niets_voor_een_kostenregel(self) -> None:
        regel = self._regel(regel_soort="emballage", ingredient=self.ingredient)

        learn_alias(regel)

        self.assertFalse(SupplierIngredientAlias.objects.filter(supplier=self.supplier).exists())

    def test_een_productregel_wordt_nog_gewoon_gekoppeld(self) -> None:
        # Regressie: de gewone weg blijft werken.
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=canonieke_sleutel("Veilingkrat groot"),
            ingredient=self.ingredient,
        )
        regel = self._regel()

        gekoppeld = apply_matches(self.levering)

        regel.refresh_from_db()
        self.assertEqual(gekoppeld, 1)
        self.assertEqual(regel.ingredient_id, self.ingredient.pk)

    def test_emballage_telt_niet_mee_in_de_massabalans(self) -> None:
        # Fail-closed: ook met een gewicht en een gekoppeld bio-ingredient blijft het buiten.
        bio = Ingredient.objects.create(
            tenant=self.tenant, name="Bio krat massabalans", is_organic=True
        )
        self.levering.leveringsdatum = date(2026, 9, 10)
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["leveringsdatum", "status"])
        self._regel(
            ruwe_naam="Rolcontainer",
            regel_soort="emballage",
            ingredient=bio,
            netto_gewicht_g=Decimal("25000"),
        )

        ingekocht, niet_meetbaar, bio_ids = _ingekocht_per_ingredient(
            self.tenant, date(2026, 9, 1), date(2026, 9, 30)
        )

        self.assertEqual(ingekocht, {})
        self.assertEqual(bio_ids, set())
        self.assertEqual(niet_meetbaar, set())


class PrijsgeheugenTests(MadeFlowTestCase):
    """De alias onthoudt de laatst bevestigde prijs; een grote afwijking wordt een hint."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal prijs")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Roomboter prijs")
        self.levering = Levering.objects.create(
            tenant=self.tenant, supplier=self.supplier, leveringsdatum=date(2026, 9, 16)
        )
        self.alias = SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=canonieke_sleutel("Roomboter 10 kg"),
            ingredient=self.ingredient,
        )

    def _regel(self, **velden: object) -> Leveringsregel:
        basis: dict[str, object] = {
            "levering": self.levering,
            "ruwe_naam": "Roomboter 10 kg",
            "hoeveelheid": Decimal("2"),
            "eenheid": "doos",
            "ingredient": self.ingredient,
            "inkoopprijs": Decimal("82.88"),
            "prijs_soort": "per_colli",
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def test_bevestigde_prijs_wordt_geleerd_met_de_leveringsdatum(self) -> None:
        self._regel()

        self.assertEqual(learn_prijzen(self.levering), 1)

        self.alias.refresh_from_db()
        self.assertEqual(self.alias.laatste_prijs, Decimal("82.88"))
        self.assertEqual(self.alias.laatste_prijs_soort, "per_colli")
        self.assertEqual(self.alias.laatste_prijs_datum, date(2026, 9, 16))

    def test_een_regel_zonder_prijs_soort_leert_niets(self) -> None:
        # Zonder soort is het getal betekenisloos, dus geen ijkpunt.
        self._regel(prijs_soort="")

        self.assertEqual(learn_prijzen(self.levering), 0)
        self.alias.refresh_from_db()
        self.assertIsNone(self.alias.laatste_prijs)

    def test_een_kostenregel_leert_niets(self) -> None:
        self._regel(regel_soort="kosten")

        self.assertEqual(learn_prijzen(self.levering), 0)

    def test_een_nieuwere_levering_overschrijft(self) -> None:
        self._regel()
        learn_prijzen(self.levering)
        nieuwer = Levering.objects.create(
            tenant=self.tenant, supplier=self.supplier, leveringsdatum=date(2026, 9, 20)
        )
        Leveringsregel.objects.create(
            levering=nieuwer,
            ruwe_naam="Roomboter 10 kg",
            hoeveelheid=Decimal("1"),
            ingredient=self.ingredient,
            inkoopprijs=Decimal("90.00"),
            prijs_soort="per_colli",
        )

        learn_prijzen(nieuwer)

        self.alias.refresh_from_db()
        self.assertEqual(self.alias.laatste_prijs, Decimal("90.00"))
        self.assertEqual(self.alias.laatste_prijs_datum, date(2026, 9, 20))

    def test_een_terugwerkend_ingevoerde_oudere_bon_overschrijft_niet(self) -> None:
        self._regel()
        learn_prijzen(self.levering)
        ouder = Levering.objects.create(
            tenant=self.tenant, supplier=self.supplier, leveringsdatum=date(2026, 8, 1)
        )
        Leveringsregel.objects.create(
            levering=ouder,
            ruwe_naam="Roomboter 10 kg",
            hoeveelheid=Decimal("1"),
            ingredient=self.ingredient,
            inkoopprijs=Decimal("50.00"),
            prijs_soort="per_colli",
        )

        learn_prijzen(ouder)

        self.alias.refresh_from_db()
        self.assertEqual(self.alias.laatste_prijs, Decimal("82.88"))

    def test_de_alias_van_een_andere_leverancier_blijft_buiten_schot(self) -> None:
        andere_supplier = Supplier.objects.create(tenant=self.tenant, name="Andere molen prijs")
        andere_alias = SupplierIngredientAlias.objects.create(
            supplier=andere_supplier,
            ruwe_naam_norm=canonieke_sleutel("Roomboter 10 kg"),
            ingredient=self.ingredient,
        )
        self._regel()

        learn_prijzen(self.levering)

        andere_alias.refresh_from_db()
        self.assertIsNone(andere_alias.laatste_prijs)


class PrijsAfwijkingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal afwijking")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Roomboter afwijking")
        self.alias = SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm="roomboter",
            ingredient=self.ingredient,
            laatste_prijs=Decimal("80.00"),
            laatste_prijs_soort="per_colli",
            laatste_prijs_datum=date(2026, 9, 1),
        )

    def test_dezelfde_soort_geeft_de_breuk(self) -> None:
        self.assertEqual(
            prijs_afwijking(Decimal("100.00"), "per_colli", self.alias), Decimal("0.25")
        )

    def test_goedkoper_geeft_een_negatieve_afwijking(self) -> None:
        self.assertEqual(
            prijs_afwijking(Decimal("40.00"), "per_colli", self.alias), Decimal("-0.5")
        )

    def test_een_andere_soort_wordt_niet_vergeleken(self) -> None:
        self.assertIsNone(prijs_afwijking(Decimal("100.00"), "per_kg", self.alias))

    def test_zonder_vorige_prijs_geen_vergelijking(self) -> None:
        self.alias.laatste_prijs = None

        self.assertIsNone(prijs_afwijking(Decimal("100.00"), "per_colli", self.alias))

    def test_vorige_prijs_nul_geeft_geen_deling_door_nul(self) -> None:
        self.alias.laatste_prijs = Decimal("0.00")

        self.assertIsNone(prijs_afwijking(Decimal("100.00"), "per_colli", self.alias))

    def test_zonder_alias_geen_vergelijking(self) -> None:
        self.assertIsNone(prijs_afwijking(Decimal("100.00"), "per_colli", None))

    def test_de_drempel_ligt_op_vijfentwintig_procent(self) -> None:
        self.assertEqual(PRIJS_AFWIJKING_DREMPEL, Decimal("0.25"))
        op_de_grens = prijs_afwijking(Decimal("100.00"), "per_colli", self.alias)
        erboven = prijs_afwijking(Decimal("100.01"), "per_colli", self.alias)

        assert op_de_grens is not None and erboven is not None
        self.assertFalse(abs(op_de_grens) > PRIJS_AFWIJKING_DREMPEL)
        self.assertTrue(abs(erboven) > PRIJS_AFWIJKING_DREMPEL)


class PrijsHintsVoorRegelsTests(MadeFlowTestCase):
    """De hint die het scherm krijgt: alleen echte afwijkingen, en zonder query per regel."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal hint")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Roomboter hint")
        self.levering = Levering.objects.create(
            tenant=self.tenant, supplier=self.supplier, leveringsdatum=date(2026, 9, 16)
        )
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=canonieke_sleutel("Roomboter 10 kg"),
            ingredient=self.ingredient,
            laatste_prijs=Decimal("82.88"),
            laatste_prijs_soort="per_colli",
            laatste_prijs_datum=date(2026, 9, 1),
        )

    def _regel(self, **velden: object) -> Leveringsregel:
        basis: dict[str, object] = {
            "levering": self.levering,
            "ruwe_naam": "Roomboter 10 kg",
            "hoeveelheid": Decimal("1"),
            "inkoopprijs": Decimal("0.58"),
            "prijs_soort": "per_colli",
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def test_een_grote_afwijking_levert_de_hint_met_de_vorige_prijs(self) -> None:
        # De verschoven prijs van 9 sep: 0,58 waar vorige keer 82,88 stond.
        regel = self._regel()

        hints = prijs_hints_voor_regels(self.levering)

        afwijking, vorige = hints[regel.pk]
        self.assertLess(afwijking, Decimal("-0.9"))
        self.assertEqual(vorige, Decimal("82.88"))

    def test_een_prijs_binnen_de_drempel_geeft_geen_hint(self) -> None:
        self._regel(inkoopprijs=Decimal("85.00"))

        self.assertEqual(prijs_hints_voor_regels(self.levering), {})

    def test_zonder_leverancier_geen_hints(self) -> None:
        self.levering.supplier = None
        self.levering.save(update_fields=["supplier"])
        self._regel()

        self.assertEqual(prijs_hints_voor_regels(self.levering), {})

    def test_geen_query_per_regel(self) -> None:
        # Vier regels mogen niet vier keer zoveel queries kosten als één.
        self._regel()
        with self.assertNumQueries(2):
            prijs_hints_voor_regels(self.levering)

        for naam in ("Penne", "Kokos", "Rietsuiker"):
            self._regel(ruwe_naam=naam)
        with self.assertNumQueries(2):
            prijs_hints_voor_regels(self.levering)


class ApplyMatchesControleertNietPerRegelTests(MadeFlowTestCase):
    """De worker rekent de bon één keer na, niet één keer per gematchte regel."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal matchcontrole")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        for naam in ("Bloem", "Rogge"):
            ingredient = Ingredient.objects.create(tenant=self.tenant, name=f"{naam} mc")
            SupplierIngredientAlias.objects.create(
                supplier=self.supplier,
                ruwe_naam_norm=canonieke_sleutel(naam),
                ingredient=ingredient,
                inhoud_per_stuk=Decimal("25"),
                inhoud_eenheid="kg",
            )
            Leveringsregel.objects.create(
                levering=self.levering,
                ruwe_naam=naam,
                hoeveelheid=Decimal("2"),
                eenheid="zak",
            )

    def test_de_controle_draait_niet_mee_in_apply_matches(self) -> None:
        gekoppeld = apply_matches(self.levering)

        self.levering.refresh_from_db()
        self.assertEqual(gekoppeld, 2)
        # Het geleerde netto staat voor, maar de bon-status wacht op de worker.
        eerste = self.levering.regels.first()
        assert eerste is not None
        self.assertEqual(eerste.netto_gewicht_g, Decimal("50000.000"))
        self.assertEqual(self.levering.controle_status, "onbekend")


class StuksPerColliOverleeftDeMatchTests(MadeFlowTestCase):
    """Het middelste niveau komt van de bon en mag door geen enkel pad gewist worden.

    Gevonden door de koude blik (18 sep): `apply_matches` riep `set_regel_inhoud` zonder
    `stuks_per_colli`, waardoor 10 doos x 6 pakken x 1 liter na de match 10 liter werd in
    plaats van 60, en dat als bevestigd gewicht de massabalans in ging. Het veld is daarna
    verplicht gemaakt, zodat elke aanroeper moet zeggen wat hij bedoelt.
    """

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal spc")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Haverdrank spc")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=canonieke_sleutel("Haverdrank Barista B"),
            ingredient=self.ingredient,
            inhoud_per_stuk=Decimal("1"),
            inhoud_eenheid="l",
        )
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Haverdrank Barista B",
            hoeveelheid=Decimal("10"),
            eenheid="doos",
            stuks_per_colli=Decimal("6"),
            inkoopprijs=Decimal("2.03"),
            prijs_soort="per_stuk",
            bedrag=Decimal("121.80"),
        )

    def test_de_match_laat_stuks_per_colli_staan(self) -> None:
        apply_matches(self.levering)

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.stuks_per_colli, Decimal("6"))

    def test_het_netto_telt_alle_zestig_liter_en_niet_tien(self) -> None:
        apply_matches(self.levering)

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.netto_gewicht_g, Decimal("60000.000"))

    def test_de_regel_blijft_rondrekenen_na_de_match(self) -> None:
        # 10 x 6 x 2,03 = 121,80. Met een gewist middelste niveau werd dit vals rood.
        apply_matches(self.levering)
        controleer_levering(self.levering)

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.controle_status, "groen")
