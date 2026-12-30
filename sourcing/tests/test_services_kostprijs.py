"""Tests voor het doorzetten van de inkoopprijs naar ``Ingredient.cost_per_kg``."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient, IngredientChangeLog
from recipes.services.ingredient_crud import create_ingredient, update_ingredient
from sourcing.models import (
    BonControleStatus,
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    Leveringsregel,
    LeveringStatus,
    RegelControleStatus,
    RegelSoort,
    Supplier,
)
from sourcing.services.factuur_intake import (
    PrijsVragen,
    maak_levering_uit_factuurregel,
    neem_prijzen_over,
)
from sourcing.services.kostprijs import (
    bereken_voorstellen,
    laatste_prijslog,
    mag_overschrijven,
    werk_kostprijzen_bij,
)
from sourcing.services.levering_bevestigen import bevestig_levering, vragen_bij_levering
from sourcing.services.leveringsregel_edit import set_regel_inhoud

VANDAAG = date(2026, 5, 6)


class KostprijsTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Testmolen")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Testbloem")

    def _regel(
        self,
        dag: date = VANDAAG,
        levering: Levering | None = None,
        status: str = LeveringStatus.CONCEPT,
        **velden: object,
    ) -> Leveringsregel:
        levering = levering or Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=dag,
            status=status,
            controle_status=BonControleStatus.ROND,
        )
        basis: dict[str, object] = {
            "levering": levering,
            "ruwe_naam": "Tarwebloem 25 kg",
            "ingredient": self.ingredient,
            "hoeveelheid": Decimal("4"),
            "eenheid": "zak",
            "stuks_per_colli": Decimal("1"),
            "inhoud_per_stuk": Decimal("25"),
            "inhoud_eenheid": "kg",
            "netto_gewicht_g": Decimal("100000"),
            "inkoopprijs": Decimal("30.00"),
            "prijs_soort": "per_colli",
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def _bevestig(self, regel: Leveringsregel, **opties: object) -> None:
        # Deze tests gaan over de som; op elke vraag zegt de bakker "klopt" (zie test_vragen).
        vragen = vragen_bij_levering(regel.levering, list(regel.levering.regels.all()))
        opties.setdefault("antwoorden", {vraag.sleutel: "klopt" for vraag in vragen})
        bevestig_levering(regel.levering, actor=self.user, **opties)  # type: ignore[arg-type]

    def _neem_over(self, factuur: Inkoopfactuur, **opties: object) -> None:
        try:
            neem_prijzen_over(factuur, **opties)  # type: ignore[arg-type]
        except PrijsVragen as exc:
            klopt = {vraag.sleutel: "klopt" for vraag in exc.vragen}
            neem_prijzen_over(factuur, antwoorden=klopt, **opties)  # type: ignore[arg-type]

    def _prijs(self) -> Decimal | None:
        self.ingredient.refresh_from_db()
        return self.ingredient.cost_per_kg

    def _factuurregel(self, regel: Leveringsregel, **velden: object) -> Inkoopfactuur:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.supplier)
        basis: dict[str, object] = {
            "factuur": factuur,
            "leveringsregel": regel,
            "ruwe_naam": "Tarwebloem",
            "hoeveelheid": Decimal("4"),
            "eenheid": "zak",
            "prijs": Decimal("35.00"),
            "prijs_soort": "per_stuk",
        }
        basis.update(velden)
        InkoopfactuurRegel.objects.create(**basis)
        return factuur

    def test_bevestigen_zet_de_kiloprijs_met_herkomst(self) -> None:
        regel = self._regel()
        self._bevestig(regel)

        self.assertEqual(self._prijs(), Decimal("1.20"))
        log = IngredientChangeLog.objects.get(ingredient=self.ingredient)
        self.assertEqual(log.user, self.user)
        self.assertEqual(
            log.changes["herkomst"],
            {
                "bron": "levering",
                "levering_id": regel.levering_id,
                "datum": "2026-05-06",
                "leverancier": "Testmolen",
            },
        )

    def test_elke_prijssoort_rekent_naar_een_kiloprijs(self) -> None:
        gevallen = [("per_kg", "1.45", "1.45"), ("regel_totaal", "130", "1.30")]
        for soort, prijs, verwacht in gevallen:
            with self.subTest(soort=soort):
                self._bevestig(self._regel(inkoopprijs=Decimal(prijs), prijs_soort=soort))
                self.assertEqual(self._prijs(), Decimal(verwacht))

    def test_per_stuk_is_op_een_pakbon_het_binnenste_stuk(self) -> None:
        # 2 dozen x 6 pakken x 1 kg a 3,00 per pak = 36,00 voor 12 kg.
        self._bevestig(
            self._regel(
                hoeveelheid=Decimal("2"),
                stuks_per_colli=Decimal("6"),
                inhoud_per_stuk=Decimal("1"),
                netto_gewicht_g=Decimal("12000"),
                inkoopprijs=Decimal("3.00"),
                prijs_soort="per_stuk",
            )
        )
        self.assertEqual(self._prijs(), Decimal("3.00"))

    def test_wat_niet_vaststaat_wijzigt_niets(self) -> None:
        gevallen: list[dict[str, object]] = [
            {"prijs_soort": ""},
            {"inkoopprijs": None},
            {"inkoopprijs": Decimal("0")},
            {"inkoopprijs": Decimal("-30")},
            {"prijs_incl_btw": True},
            {"regel_soort": RegelSoort.KOSTEN},
            {"netto_gewicht_g": Decimal("10")},
            {"dag": VANDAAG + timedelta(days=1)},
        ]
        for velden in gevallen:
            with self.subTest(velden=velden):
                self._bevestig(self._regel(**velden))  # type: ignore[arg-type]
                self.assertIsNone(self._prijs())
        self.assertFalse(IngredientChangeLog.objects.exists())

    def test_toch_bevestigd_geeft_geen_kostprijs(self) -> None:
        regel = self._regel()
        regel.levering.controle_status = BonControleStatus.ONBEKEND
        regel.levering.save(update_fields=["controle_status"])
        self._bevestig(regel, toch=True, reden="Telefonisch nagevraagd")
        self.assertIsNone(self._prijs())

    def test_oudere_bon_overschrijft_nooit_een_nieuwere(self) -> None:
        self._bevestig(self._regel(dag=VANDAAG - timedelta(days=10)))
        # Zelfde prijs, nieuwere datum: de datum moet toch opschuiven.
        self._bevestig(self._regel(dag=VANDAAG - timedelta(days=2)))
        self._bevestig(self._regel(dag=VANDAAG - timedelta(days=5), inkoopprijs=Decimal("50")))
        self.assertEqual(self._prijs(), Decimal("1.20"))
        self._bevestig(self._regel(inkoopprijs=Decimal("40")))
        self.assertEqual(self._prijs(), Decimal("1.60"))

    def test_handmatige_prijs_wijkt_alleen_voor_een_latere_levering(self) -> None:
        update_ingredient(self.ingredient, self.tenant, cost_per_kg=Decimal("2.00"))
        self._bevestig(self._regel())
        self.assertEqual(self._prijs(), Decimal("2.00"))

        IngredientChangeLog.objects.update(
            created_at=IngredientChangeLog.objects.get().created_at - timedelta(days=3)
        )
        self._bevestig(self._regel())
        self.assertEqual(self._prijs(), Decimal("1.20"))

    def test_bewuste_nul_blijft_altijd_staan(self) -> None:
        update_ingredient(self.ingredient, self.tenant, cost_per_kg=Decimal("0.00"))
        IngredientChangeLog.objects.update(created_at="2026-05-01T10:00:00Z")
        self._bevestig(self._regel())
        self.assertEqual(self._prijs(), Decimal("0.00"))

    def test_prijs_zonder_spoor_wijkt_voor_een_levering_na_het_aanmaken(self) -> None:
        for aangemaakt, verwacht in (("2026-05-06", "1.30"), ("2026-05-01", "1.20")):
            with self.subTest(aangemaakt=aangemaakt):
                Ingredient.objects.filter(pk=self.ingredient.pk).update(
                    cost_per_kg=Decimal("1.30"), created_at=f"{aangemaakt}T10:00:00Z"
                )
                self.ingredient.refresh_from_db()
                self._bevestig(self._regel())
                self.assertEqual(self._prijs(), Decimal(verwacht))

    def test_meerdere_regels_geven_het_gewogen_gemiddelde(self) -> None:
        regel = self._regel()
        self._regel(
            levering=regel.levering,
            hoeveelheid=Decimal("12"),
            netto_gewicht_g=Decimal("300000"),
            inkoopprijs=Decimal("20"),
        )
        self._bevestig(regel)
        self.assertEqual(self._prijs(), Decimal("0.90"))

    def test_ingredient_van_een_andere_tenant_blijft_ongemoeid(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-kostprijs")
        vreemd = Ingredient.objects.create(tenant=ander, name="Vreemde bloem")
        regel = self._regel(ingredient=vreemd, status=LeveringStatus.BEVESTIGD)

        self.assertEqual(werk_kostprijzen_bij([regel], actor=self.user), 0)
        vreemd.refresh_from_db()
        self.assertIsNone(vreemd.cost_per_kg)

    def test_factuur_akkoord_zet_de_kiloprijs(self) -> None:
        regel = self._regel(status=LeveringStatus.BEVESTIGD, inkoopprijs=None, prijs_soort="")
        self._neem_over(self._factuurregel(regel), actor=self.user)

        self.assertEqual(self._prijs(), Decimal("1.40"))
        log = IngredientChangeLog.objects.get(ingredient=self.ingredient)
        self.assertEqual(log.changes["herkomst"]["bron"], "inkoopfactuur")
        self.assertEqual(log.user, self.user)

    def test_factuur_per_stuk_rekent_per_geleverd_stuk(self) -> None:
        # 2 dozen van 6 x 1 kg, 18,00 per doos: 36,00 voor 12 kg, niet 216,00.
        regel = self._regel(
            status=LeveringStatus.BEVESTIGD,
            hoeveelheid=Decimal("2"),
            stuks_per_colli=Decimal("6"),
            inhoud_per_stuk=Decimal("1"),
            netto_gewicht_g=Decimal("12000"),
        )
        self._neem_over(self._factuurregel(regel, hoeveelheid=Decimal("2"), prijs=Decimal("18")))
        self.assertEqual(self._prijs(), Decimal("3.00"))

    def test_factuur_die_niet_bij_de_levering_past_wijzigt_niets(self) -> None:
        gevallen: list[dict[str, object]] = [
            {"hoeveelheid": Decimal("9")},
            {"hoeveelheid": None, "prijs_soort": "regel_totaal"},
            {"hoeveelheid": Decimal("4"), "eenheid": "kg", "prijs_soort": "regel_totaal"},
            {"prijs_incl_btw": True},
        ]
        for velden in gevallen:
            with self.subTest(velden=velden):
                regel = self._regel(status=LeveringStatus.BEVESTIGD)
                self._neem_over(self._factuurregel(regel, **velden))
                self.assertIsNone(self._prijs())

    def test_factuur_in_zakken_past_niet_op_een_levering_in_kilos(self) -> None:
        regel = self._regel(
            status=LeveringStatus.BEVESTIGD,
            hoeveelheid=Decimal("10"),
            eenheid="kg",
            netto_gewicht_g=None,
        )
        totaal = {"prijs": Decimal("362.50"), "prijs_soort": "regel_totaal"}
        self._neem_over(self._factuurregel(regel, hoeveelheid=Decimal("10"), **totaal))
        self.assertIsNone(self._prijs())
        InkoopfactuurRegel.objects.all().delete()
        self._neem_over(self._factuurregel(regel, hoeveelheid=Decimal("10"), eenheid="", **totaal))
        self.assertEqual(self._prijs(), Decimal("36.25"))

    def test_factuur_op_een_concept_levering_wacht_op_bevestiging(self) -> None:
        # Na bevestigen blijft per_stuk het geleverde stuk van de factuur (18,00 per doos).
        regel = self._regel(
            hoeveelheid=Decimal("2"),
            stuks_per_colli=Decimal("6"),
            inhoud_per_stuk=Decimal("1"),
            netto_gewicht_g=Decimal("12000"),
        )
        self._neem_over(self._factuurregel(regel, hoeveelheid=Decimal("2"), prijs=Decimal("18")))
        self.assertIsNone(self._prijs())

        self._bevestig(regel)
        self.assertEqual(self._prijs(), Decimal("3.00"))

    def test_kale_kiloregel_heeft_een_bekend_gewicht(self) -> None:
        gevallen: list[tuple[str, str, str, str, str]] = [
            ("250", "kg", "1.45", "per_kg", "1.45"),
            ("250", "KG ", "350.00", "regel_totaal", "1.40"),
            ("5000", "g", "10.00", "regel_totaal", "2.00"),
        ]
        for aantal, eenheid, prijs, soort, verwacht in gevallen:
            with self.subTest(aantal=aantal, eenheid=eenheid, soort=soort):
                regel = self._regel(
                    netto_gewicht_g=None,
                    hoeveelheid=Decimal(aantal),
                    eenheid=eenheid,
                    inkoopprijs=Decimal(prijs),
                    prijs_soort=soort,
                )
                self._bevestig(regel)
                self.assertEqual(self._prijs(), Decimal(verwacht))
                regel.refresh_from_db()
                self.assertIsNone(regel.netto_gewicht_g)

    def test_liter_lepel_en_lege_eenheid_zijn_geen_gewicht(self) -> None:
        for eenheid in ("l", "ml", "el", "", "zak"):
            with self.subTest(eenheid=eenheid):
                regel = self._regel(
                    status=LeveringStatus.BEVESTIGD,
                    netto_gewicht_g=None,
                    hoeveelheid=Decimal("10"),
                    eenheid=eenheid,
                    prijs_soort="regel_totaal",
                )
                self.assertEqual(werk_kostprijzen_bij([regel], actor=self.user), 0)

    def test_netto_nul_is_geen_gewicht(self) -> None:
        regel = self._regel(status=LeveringStatus.BEVESTIGD, netto_gewicht_g=Decimal("0"))
        self.assertEqual(werk_kostprijzen_bij([regel], actor=self.user), 0)

    def test_colliprijs_bij_een_aantal_in_kg_telt_alleen_als_de_regel_rondrekent(self) -> None:
        # "100 kg" a 36,25 per zak is geen 36,25 per kilo. Rekent de bon rond (100 x 1,45 =
        # 145,00), dan is het label per_colli wel fout gekozen maar het bedrag juist.
        velden: dict[str, object] = {
            "hoeveelheid": Decimal("100"),
            "eenheid": "kg",
            "netto_gewicht_g": None,
        }
        self._bevestig(self._regel(inkoopprijs=Decimal("36.25"), **velden))  # type: ignore[arg-type]
        self.assertIsNone(self._prijs())

        groen = {**velden, "bedrag": Decimal("145"), "controle_status": RegelControleStatus.GROEN}
        self._bevestig(self._regel(inkoopprijs=Decimal("1.45"), **groen))  # type: ignore[arg-type]
        self.assertEqual(self._prijs(), Decimal("1.45"))

    def test_levering_uit_een_factuurregel_krijgt_bij_akkoord_een_kostprijs(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.supplier)
        regel = InkoopfactuurRegel.objects.create(
            factuur=factuur,
            ruwe_naam="Tarwebloem",
            hoeveelheid=Decimal("250"),
            eenheid="kg",
            prijs=Decimal("362.50"),
            prijs_soort="regel_totaal",
        )
        maak_levering_uit_factuurregel(regel, self.ingredient)
        self.assertIsNone(self._prijs())

        self._neem_over(factuur, actor=self.user)
        self.assertEqual(self._prijs(), Decimal("1.45"))

    def test_netto_dat_de_kilos_van_de_bon_tegenspreekt_telt_niet(self) -> None:
        # 18 november 2026: "250 kg in 10 x 25 kg zak" stond als 62.500 kg in de massabalans.
        for aantal, netto in (("250", "62500000"), ("20", "200000")):
            with self.subTest(aantal=aantal):
                regel = self._regel(
                    status=LeveringStatus.BEVESTIGD,
                    hoeveelheid=Decimal(aantal),
                    eenheid="kg",
                    netto_gewicht_g=Decimal(netto),
                    inkoopprijs=Decimal("900"),
                    prijs_soort="regel_totaal",
                )
                self.assertEqual(werk_kostprijzen_bij([regel], actor=self.user), 0)

    def test_factuur_na_toch_bevestigen_boven_de_grens_wijzigt_niets(self) -> None:
        regel = self._regel(
            netto_gewicht_g=Decimal("62500000"),
            inkoopprijs=Decimal("900"),
            prijs_soort="regel_totaal",
        )
        self._bevestig(regel, toch=True, reden="Telefonisch nagevraagd")
        self._neem_over(self._factuurregel(regel, prijs=Decimal("900"), prijs_soort="regel_totaal"))
        self.assertIsNone(self._prijs())

    def test_kilo_voluit_vermenigvuldigt_de_verpakking_niet(self) -> None:
        for eenheid in ("kg", "kg.", "Kilo", "kilogram"):
            with self.subTest(eenheid=eenheid):
                regel = self._regel(hoeveelheid=Decimal("250"), eenheid=eenheid)
                set_regel_inhoud(
                    regel,
                    inhoud_per_stuk=Decimal("25"),
                    inhoud_eenheid="kg",
                    inkoopprijs=Decimal("362.50"),
                    prijs_soort="regel_totaal",
                    stuks_per_colli=Decimal("10"),
                    hercontroleren=False,
                )
                self.assertEqual(regel.netto_gewicht_g, Decimal("250000"))
                self._bevestig(regel)
                self.assertEqual(self._prijs(), Decimal("1.45"))

    def test_beginprijs_wijkt_voor_een_latere_levering(self) -> None:
        self.ingredient, _info = create_ingredient(
            self.tenant, "Nieuwe bloem", cost_per_kg=Decimal("2.00"), user=self.user
        )
        self._bevestig(self._regel())
        self.assertEqual(self._prijs(), Decimal("2.00"))

        log = IngredientChangeLog.objects.get()
        IngredientChangeLog.objects.update(created_at=log.created_at - timedelta(days=3))
        self._bevestig(self._regel())
        self.assertEqual(self._prijs(), Decimal("1.20"))

    def test_factuur_in_liters_met_een_prijs_per_can_wijzigt_niets(self) -> None:
        regel = self._regel(
            status=LeveringStatus.BEVESTIGD,
            hoeveelheid=Decimal("20"),
            eenheid="l",
            netto_gewicht_g=Decimal("20000"),
        )
        self._neem_over(self._factuurregel(regel, hoeveelheid=Decimal("20"), eenheid="l"))
        self.assertIsNone(self._prijs())

    def test_verwaarloosbaar_gewicht_deelt_niet_door_nul(self) -> None:
        regel = self._regel(hoeveelheid=Decimal("0.004"), eenheid="g", netto_gewicht_g=None)
        regel.prijs_soort = "regel_totaal"
        regel.save(update_fields=["prijs_soort"])
        regel.levering.status = LeveringStatus.BEVESTIGD
        self.assertEqual(werk_kostprijzen_bij([regel], actor=self.user), 0)

    def test_fout_in_de_kostprijs_laat_de_levering_concept(self) -> None:
        regel = self._regel()
        pad = "sourcing.services.levering_bevestigen.werk_kostprijzen_bij"
        with patch(pad, side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self._bevestig(regel)
        regel.levering.refresh_from_db()
        self.assertEqual(regel.levering.status, LeveringStatus.CONCEPT)

    def test_voorstel_schrijft_niets_en_overslaan_houdt_de_oude_prijs(self) -> None:
        regel = self._regel()
        self.assertEqual(bereken_voorstellen([regel]), [])
        (voorstel,) = bereken_voorstellen([regel], ook_concept=True)
        self.assertEqual(voorstel.prijs, Decimal("1.20"))
        self.assertFalse(voorstel.uit_factuur)
        self.assertIsNone(self._prijs())

        regel.levering.status = LeveringStatus.BEVESTIGD
        self.assertEqual(
            werk_kostprijzen_bij(
                [regel], actor=self.user, overslaan={(regel.levering_id, self.ingredient.pk)}
            ),
            0,
        )
        self.assertTrue(
            mag_overschrijven(self.ingredient, VANDAAG, laatste_prijslog(self.ingredient))
        )
