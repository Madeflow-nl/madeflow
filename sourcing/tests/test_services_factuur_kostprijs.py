"""Van factuur en bon naar kostprijs: de punten uit de koude blik van 3 december 2026."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient, IngredientChangeLog
from recipes.services.ingredient_crud import update_ingredient
from sourcing.models import (
    BonControleStatus,
    Inkoopfactuur,
    LeverdatumBron,
    Levering,
    Leveringsregel,
    LeveringStatus,
    RegelControleStatus,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.factuur_extract import FactuurExtractie, FactuurRegel
from sourcing.services.factuur_intake import (
    PrijsVragen,
    apply_extractie_to_factuur,
    factuur_rekent_rond,
    maak_levering_uit_factuurregel,
    neem_prijzen_over,
)
from sourcing.services.factuur_match import (
    koppel_factuurregels,
    leverdatum_van,
    onzekere_koppelingen,
)
from sourcing.services.levering_bevestigen import bevestig_levering, vragen_bij_levering
from sourcing.services.massabalans import _regel_grammen
from sourcing.services.pakbon_controle_opslag import controleer_levering
from sourcing.services.pakbon_normalize import canonieke_sleutel
from sourcing.services.vragen import Vraag, oudere_onzekere

VROEG, LAAT = date(2026, 4, 8), date(2026, 4, 22)
ZAK = {
    "hoeveelheid": Decimal("4"),
    "eenheid": "zak",
    "stuks_per_colli": Decimal("1"),
    "inhoud_per_stuk": Decimal("25"),
    "inhoud_eenheid": "kg",
    "netto_gewicht_g": Decimal("100000"),
    "prijs_soort": "per_colli",
}


class FactuurKostprijsTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.molen = Supplier.objects.create(tenant=self.tenant, name="Molen A")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem")
        SupplierIngredientAlias.objects.create(
            supplier=self.molen, ruwe_naam_norm=canonieke_sleutel("Bloem"), ingredient=self.bloem
        )

    def _regel(
        self,
        dag: date,
        prijs: str | None,
        **velden: object,
    ) -> Leveringsregel:
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.molen,
            leveringsdatum=dag,
            controle_status=str(velden.pop("controle", BonControleStatus.ROND)),
        )
        basis: dict[str, object] = {
            "levering": levering,
            "ruwe_naam": "Bloem",
            "ingredient": self.bloem,
            "hoeveelheid": Decimal("250"),
            "eenheid": "kg",
            "inkoopprijs": Decimal(prijs) if prijs else None,
            "prijs_soort": "per_kg" if prijs else "",
        }
        return Leveringsregel.objects.create(**{**basis, **velden})

    def _bevestigd(self, dag: date, prijs: str | None, **velden: object) -> Leveringsregel:
        regel = self._regel(dag, prijs, **velden)
        bevestig_levering(regel.levering, actor=self.user)
        return regel

    def _vragen(self, regel: Leveringsregel) -> list[Vraag]:
        return vragen_bij_levering(regel.levering, [regel])

    def _factuur(
        self,
        *regels: tuple[str | None, str],
        totaal: float = 0,
        incl: bool = False,
        kg: float = 250,
    ) -> Inkoopfactuur:
        """Gelezen factuur van 30 april met (leverdatum, kiloprijs) per regel, al gekoppeld."""
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.molen)
        gelezen = [
            FactuurRegel("Bloem", kg, "kg", dag, float(prijs), "per_kg", False, True)
            for dag, prijs in regels
        ]
        totaal = totaal or sum(kg * float(prijs) for _dag, prijs in regels)
        apply_extractie_to_factuur(
            factuur, FactuurExtractie("Molen A", "2026-04-30", "F1", totaal, incl, True, gelezen)
        )
        koppel_factuurregels(factuur)
        return factuur

    def _prijs(self) -> Decimal | None:
        self.bloem.refresh_from_db()
        return self.bloem.cost_per_kg

    def _handprijs(self, prijs: str) -> None:
        update_ingredient(self.bloem, self.tenant, cost_per_kg=Decimal(prijs))
        IngredientChangeLog.objects.update(created_at="2026-03-01T10:00:00Z")

    # --- 1. maandfactuur ---

    def test_maandfactuur_met_leverdatum_houdt_de_nieuwste_prijs(self) -> None:
        for volgorde in ((VROEG, LAAT), (LAAT, VROEG)):
            with self.subTest(volgorde=volgorde):
                Levering.objects.all().delete()
                Inkoopfactuur.objects.all().delete()
                prijzen = {VROEG: "1.40", LAAT: "1.50"}
                regels = {dag: self._bevestigd(dag, prijzen[dag]) for dag in prijzen}
                factuur = self._factuur(*((dag.isoformat(), prijzen[dag]) for dag in volgorde))
                self.assertEqual(onzekere_koppelingen(factuur), {})
                neem_prijzen_over(factuur, actor=self.user)
                self.assertEqual(self._prijs(), Decimal("1.50"))
                for dag, regel in regels.items():
                    regel.refresh_from_db()
                    self.assertEqual(regel.inkoopprijs, Decimal(prijzen[dag]))

    def test_maandfactuur_zonder_datum_op_volgorde_gaat_goed(self) -> None:
        self._bevestigd(VROEG, "1.40")
        self._bevestigd(LAAT, "1.50")
        neem_prijzen_over(self._factuur((None, "1.40"), (None, "1.50")), actor=self.user)
        self.assertEqual(self._prijs(), Decimal("1.50"))

    def test_maandfactuur_zonder_datum_nieuwste_eerst_vraagt_het(self) -> None:
        self._bevestigd(VROEG, "1.40")
        self._bevestigd(LAAT, "1.50")
        factuur = self._factuur((None, "1.50"), (None, "1.40"))
        with self.assertRaises(PrijsVragen) as fout:
            neem_prijzen_over(factuur, actor=self.user)
        (vraag,) = fout.exception.vragen
        self.assertIn("meer prijzen", vraag.uitleg)
        neem_prijzen_over(factuur, actor=self.user, antwoorden={vraag.sleutel: "oud"})
        self.assertEqual(self._prijs(), Decimal("1.50"))

    def test_een_factuurregel_met_een_tweede_levering_die_het_ook_kan_zijn(self) -> None:
        self._bevestigd(VROEG, "1.40")
        self._bevestigd(LAAT, "1.50")
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(self._factuur((None, "1.40")), actor=self.user)

    def test_regel_zonder_ingevoerde_levering_pakt_die_van_een_ander_niet(self) -> None:
        laat = self._bevestigd(LAAT, None, controle=BonControleStatus.GEEN_PRIJZEN)
        eerste, tweede = self._factuur(
            (VROEG.isoformat(), "1.40"), (LAAT.isoformat(), "1.50")
        ).regels.all()
        self.assertIsNone(eerste.leveringsregel_id)
        self.assertEqual(tweede.leveringsregel_id, laat.pk)

    def test_leverdatum_van_vorig_jaar_telt_niet(self) -> None:
        regel = self._factuur(("2025-04-22", "1.40")).regels.get()
        self.assertIsNone(leverdatum_van(regel))
        levering = maak_levering_uit_factuurregel(regel, self.bloem).levering
        self.assertEqual(levering.leveringsdatum, date(2026, 4, 30))

    def test_leverancier_op_factuurdatum_volgt_de_factuurdatum(self) -> None:
        self.molen.leverdatum_bron = LeverdatumBron.FACTUURDATUM
        self.molen.save()
        regel = self._factuur((VROEG.isoformat(), "1.40")).regels.get()
        levering = maak_levering_uit_factuurregel(regel, self.bloem).levering
        self.assertEqual(levering.leveringsdatum, date(2026, 4, 30))

    def test_leverdatum_ver_naast_de_levering_koppelt_wel_maar_vraagt_de_prijs(self) -> None:
        laat = self._bevestigd(LAAT, "1.50")
        factuur = self._factuur((VROEG.isoformat(), "1.40"))
        self.assertEqual(factuur.regels.get().leveringsregel_id, laat.pk)
        with self.assertRaises(PrijsVragen) as fout:
            neem_prijzen_over(factuur, actor=self.user)
        (vraag,) = fout.exception.vragen
        self.assertEqual(
            vraag.opties,
            (("klopt", "Ja, € 1,40 is de nieuwste prijs"), ("oud", "Nee, € 1,50 houden")),
        )
        neem_prijzen_over(factuur, actor=self.user, antwoorden={vraag.sleutel: "oud"})
        self.assertEqual(self._prijs(), Decimal("1.50"))

    def test_gewogen_krat_vraagt_niets_over_het_bedrag(self) -> None:
        krat = {
            "hoeveelheid": Decimal("1"),
            "eenheid": "krat",
            "stuks_per_colli": Decimal("2"),
            "inhoud_per_stuk": Decimal("6"),
            "inhoud_eenheid": "kg",
            "netto_gewicht_g": Decimal("12000"),
        }
        self._bevestigd(VROEG, "3.50", bedrag=Decimal("38.50"), **krat)
        self.assertEqual(
            self._vragen(self._regel(LAAT, "3.60", bedrag=Decimal("39.60"), **krat)), []
        )

    def test_een_ander_product_op_die_dag_steelt_de_levering_niet(self) -> None:
        zout = Ingredient.objects.create(tenant=self.tenant, name="Zeezout grof")
        self._regel(VROEG, None, ingredient=zout, ruwe_naam="Zout")
        laat = self._bevestigd(LAAT, "1.50")
        Levering.objects.update(status=LeveringStatus.BEVESTIGD)
        regels = self._factuur((VROEG.isoformat(), "1.40"), (LAAT.isoformat(), "1.50")).regels
        self.assertEqual(regels.get(leverdatum=LAAT).leveringsregel_id, laat.pk)
        self.assertIsNone(regels.get(leverdatum=VROEG).leveringsregel_id)

    def test_andere_prijs_op_de_factuur_vraagt_ook_zonder_kostprijs(self) -> None:
        self._bevestigd(LAAT, None, controle=BonControleStatus.GEEN_PRIJZEN)
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(self._factuur((None, "1.50"), (None, "1.40")), actor=self.user)

    def test_nieuwste_prijs_met_een_open_regel_ernaast_vraagt(self) -> None:
        self._bevestigd(LAAT, "1.50")
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(self._factuur((None, "1.50"), (None, "1.40")), actor=self.user)
        self.assertEqual(self._prijs(), Decimal("1.50"))

    def test_factuur_die_niet_optelt_gelooft_alleen_de_huidige_prijs(self) -> None:
        self._handprijs("1.45")
        self.bloem.refresh_from_db()
        self._handprijs("1.31")
        self._bevestigd(LAAT, None, controle=BonControleStatus.GEEN_PRIJZEN)
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(
                self._factuur((LAAT.isoformat(), "1.45"), totaal=1.0), actor=self.user
            )

    def test_eerste_prijs_op_een_factuur_die_niet_optelt_vraagt(self) -> None:
        self._bevestigd(LAAT, None, controle=BonControleStatus.GEEN_PRIJZEN)
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(self._factuur((None, "14.50"), totaal=1.0), actor=self.user)

    def test_massabalans_telt_een_aantal_zonder_eenheid_niet_als_gram(self) -> None:
        regel = self._regel(LAAT, None, hoeveelheid=Decimal("4"), eenheid="")
        self.assertIsNone(_regel_grammen(regel))

    def test_oudere_onzekere_houdt_alleen_de_nieuwste_levering_over(self) -> None:
        vroeg, laat = self._bevestigd(VROEG, "1.40"), self._bevestigd(LAAT, "1.50")
        self.assertEqual(
            oudere_onzekere([vroeg, laat], {laat.pk: True}), {(vroeg.levering_id, self.bloem.pk)}
        )
        self.assertEqual(oudere_onzekere([vroeg, laat], {}), set())

    def test_levering_uit_factuurregel_krijgt_de_leverdatum(self) -> None:
        factuur = self._factuur((VROEG.isoformat(), "1.40"))
        regel = maak_levering_uit_factuurregel(factuur.regels.get(), self.bloem)
        self.assertEqual(regel.levering.leveringsdatum, VROEG)
        neem_prijzen_over(factuur, actor=self.user)
        self._bevestigd(date(2026, 4, 29), "1.50")
        self.assertEqual(self._prijs(), Decimal("1.50"))

    def test_leverdatum_na_de_factuurdatum_wordt_niet_geloofd(self) -> None:
        self.assertIsNone(self._factuur(("2026-05-02", "1.40")).regels.get().leverdatum)

    # --- 3. boven 1000 euro per kilo ---

    def test_onmogelijke_kiloprijs_is_een_vraag_en_wordt_nooit_geschreven(self) -> None:
        self._handprijs("2.00")
        velden = {"hoeveelheid": Decimal("100"), "eenheid": "g", "prijs_soort": "regel_totaal"}
        regel = self._regel(LAAT, "200.00", **velden)
        (vraag,) = self._vragen(regel)
        self.assertEqual([waarde for waarde, _label in vraag.opties], ["oud"])
        bevestig_levering(regel.levering, actor=self.user, antwoorden={vraag.sleutel: "oud"})
        self.assertEqual(self._prijs(), Decimal("2.00"))

    def test_onmogelijke_kiloprijs_op_een_factuur_is_een_vraag(self) -> None:
        self._handprijs("2.00")
        self._bevestigd(LAAT, None, controle=BonControleStatus.GEEN_PRIJZEN)
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(self._factuur((LAAT.isoformat(), "1450.00")), actor=self.user)

    def test_saffraan_zonder_bekende_prijs_loopt_door(self) -> None:
        self._bevestigd(LAAT, "3000.00", hoeveelheid=Decimal("10"), eenheid="g")
        self.assertIsNone(self._prijs())

    # --- 4. 9% btw ---

    def test_negen_procent_btw_wordt_ook_bij_goedkope_zakken_gezien(self) -> None:
        self._bevestigd(VROEG, "28.60", **ZAK)
        self.assertEqual(self._prijs(), Decimal("1.14"))
        (vraag,) = self._vragen(self._regel(LAAT, "31.17", **ZAK))
        self.assertEqual(vraag.uitleg, "Is deze prijs inclusief btw?")
        self.assertEqual(self._vragen(self._regel(LAAT, "30.00", **ZAK)), [])

    # --- 5. regelkorting ---

    def _gecontroleerd(self, prijs: str, **velden: object) -> Leveringsregel:
        regel = self._regel(LAAT, prijs, bedrag=Decimal("326.25"), **velden)
        regel.levering.totaalbedrag = Decimal("326.25")
        regel.levering.save()
        controleer_levering(regel.levering)
        regel.refresh_from_db()
        return regel

    def test_bedrag_dat_niet_bij_prijs_en_gewicht_past_is_een_vraag(self) -> None:
        regel = self._gecontroleerd("1.45")
        (vraag,) = self._vragen(regel)
        self.assertIn("korting", vraag.uitleg)
        bevestig_levering(regel.levering, actor=self.user, antwoorden={vraag.sleutel: "oud"})
        self.assertIsNone(self._prijs())

    def test_na_een_ja_vraagt_dezelfde_korting_niet_opnieuw(self) -> None:
        regel = self._gecontroleerd("1.45")
        (vraag,) = self._vragen(regel)
        bevestig_levering(regel.levering, actor=self.user, antwoorden={vraag.sleutel: "klopt"})
        self.assertEqual(self._prijs(), Decimal("1.45"))
        self.assertEqual(self._vragen(self._gecontroleerd("1.45")), [])

    def test_rode_bonregel_met_een_factuur_in_zakken_krijgt_niets(self) -> None:
        velden = {**ZAK, "hoeveelheid": Decimal("10"), "netto_gewicht_g": Decimal("250000")}
        regel = self._gecontroleerd("36.25", **velden)
        bevestig_levering(regel.levering, actor=self.user, toch=True, reden="Korting op de regel")
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.molen)
        gelezen = FactuurRegel("Bloem", 10.0, "zak", "2026-04-22", 32.62, "per_stuk", False, True)
        apply_extractie_to_factuur(
            factuur, FactuurExtractie("Molen A", "2026-04-30", "F1", 326.2, False, True, [gelezen])
        )
        koppel_factuurregels(factuur)
        neem_prijzen_over(factuur, actor=self.user)
        self.assertIsNone(self._prijs())

    def test_rode_bonregel_krijgt_zijn_prijs_van_een_passende_factuur(self) -> None:
        velden = {**ZAK, "hoeveelheid": Decimal("10"), "netto_gewicht_g": Decimal("250000")}
        regel = self._gecontroleerd("36.25", **velden)
        self.assertEqual(regel.controle_status, RegelControleStatus.ROOD)
        bevestig_levering(regel.levering, actor=self.user, toch=True, reden="Korting op de regel")
        self.assertIsNone(self._prijs())
        neem_prijzen_over(self._factuur((LAAT.isoformat(), "1.31")), actor=self.user)
        self.assertEqual(self._prijs(), Decimal("1.31"))

    def test_rode_bonregel_met_een_ander_factuurgewicht_krijgt_niets(self) -> None:
        regel = self._gecontroleerd("9.99")
        self.assertEqual(regel.controle_status, RegelControleStatus.ROOD)
        bevestig_levering(regel.levering, actor=self.user, toch=True, reden="Prijs fout gelezen")
        neem_prijzen_over(self._factuur((LAAT.isoformat(), "1.31"), kg=100), actor=self.user)
        self.assertIsNone(self._prijs())

    # --- 6. som exclusief gelijk aan totaal inclusief ---

    def test_regels_excl_die_precies_het_totaal_incl_zijn_rekenen_niet_rond(self) -> None:
        self._handprijs("2.00")
        regel = self._regel(LAAT, None)
        Levering.objects.filter(pk=regel.levering_id).update(status=LeveringStatus.BEVESTIGD)
        factuur = self._factuur((LAAT.isoformat(), "2.18"), incl=True)
        self.assertFalse(factuur_rekent_rond(factuur))
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(factuur, actor=self.user)
