"""Tests voor het opslaan van de rekencontrole op een echte Levering.

De pure rekenweg staat in ``test_services_pakbon_controle.py``; hier gaat het om de
ORM-laag: wanneer draait de controle, wat komt er in de velden, en blijft de massabalans
fail-closed (een berekende suggestie telt nooit als netto). Het opnieuw controleren na een
correctie van de bakker staat in ``ControleNaCorrectieTests``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    BonControleStatus,
    Levering,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
    RegelControleStatus,
    RegelSoort,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.leveringsregel_edit import (
    corrigeer_regel,
    set_regel_inhoud,
    verwijder_regel,
)
from sourcing.services.match import learn_prijzen
from sourcing.services.pakbon_controle import BonStatus, RegelStatus
from sourcing.services.pakbon_controle_opslag import (
    controleer_levering,
    hercontroleer,
    naar_invoer,
)
from sourcing.services.pakbon_normalize import canonieke_sleutel


class VocabulaireTests(MadeFlowTestCase):
    """De pure service kent geen Django; dan mogen de twee woordenlijsten niet uit elkaar lopen."""

    def test_regelstatussen_zijn_gelijk_aan_de_modelkeuzes(self) -> None:
        pure = {RegelStatus.GROEN, RegelStatus.ROOD, RegelStatus.ONBEKEND}

        self.assertEqual(pure, set(RegelControleStatus.values))

    def test_bonstatussen_passen_in_de_modelkeuzes(self) -> None:
        pure = {
            BonStatus.ROND,
            BonStatus.ROOD,
            BonStatus.SOM_WIJKT_AF,
            BonStatus.GEEN_TOTAAL,
            BonStatus.GEEN_PRIJZEN,
        }

        self.assertTrue(pure.issubset(set(BonControleStatus.values)))
        # Het model kent er één extra: nog niet gecontroleerd.
        self.assertIn(BonControleStatus.ONBEKEND, BonControleStatus.values)


class ControleerLeveringTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal opslag")
        self.levering = Levering.objects.create(
            tenant=self.tenant, supplier=self.supplier, totaalbedrag=Decimal("218.00")
        )

    def _regel(self, **velden: Any) -> Leveringsregel:
        basis: dict[str, Any] = {
            "levering": self.levering,
            "ruwe_naam": "Roomboter 10 kg",
            "hoeveelheid": Decimal("2"),
            "eenheid": "doos",
            "stuks_per_colli": Decimal("1"),
            "inhoud_per_stuk": Decimal("10"),
            "inhoud_eenheid": "kg",
            "inkoopprijs": Decimal("82.88"),
            "prijs_soort": PrijsSoort.PER_COLLI,
            "bedrag": Decimal("165.76"),
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def test_kloppende_bon_krijgt_status_en_score(self) -> None:
        self._regel()
        self._regel(
            ruwe_naam="Bezorgbijdrage",
            hoeveelheid=Decimal("1"),
            stuks_per_colli=None,
            inhoud_per_stuk=None,
            inhoud_eenheid="",
            inkoopprijs=Decimal("52.24"),
            prijs_soort=PrijsSoort.REGEL_TOTAAL,
            bedrag=Decimal("52.24"),
            regel_soort=RegelSoort.KOSTEN,
        )

        controleer_levering(self.levering)

        self.levering.refresh_from_db()
        self.assertEqual(self.levering.controle_status, BonControleStatus.ROND)
        self.assertEqual(self.levering.controle_groen, 2)
        self.assertEqual(self.levering.controle_rood, 0)
        self.assertEqual(self.levering.controle_verschil, Decimal("0"))
        for regel in self.levering.regels.all():
            self.assertEqual(regel.controle_status, RegelControleStatus.GROEN)

    def test_verschoven_prijs_wordt_rood_op_regel_en_bon(self) -> None:
        self._regel()
        fout = self._regel(
            ruwe_naam="Penne volkoren",
            hoeveelheid=Decimal("1"),
            inhoud_per_stuk=Decimal("6"),
            inkoopprijs=Decimal("0.58"),
            prijs_soort=PrijsSoort.PER_STUK,
            bedrag=Decimal("20.40"),
        )

        controleer_levering(self.levering)

        fout.refresh_from_db()
        self.levering.refresh_from_db()
        self.assertEqual(fout.controle_status, RegelControleStatus.ROOD)
        self.assertEqual(self.levering.controle_status, BonControleStatus.ROOD)
        self.assertEqual(self.levering.controle_rood, 1)

    def test_gewogen_partij_vult_de_suggestie_maar_nooit_het_netto(self) -> None:
        # Fail-closed invariant van de massabalans: alleen bevestigd netto telt mee.
        citroenen = self._regel(
            ruwe_naam="Citroenen 3-4",
            hoeveelheid=Decimal("2"),
            inhoud_per_stuk=Decimal("6"),
            inkoopprijs=Decimal("1.66"),
            prijs_soort=PrijsSoort.PER_KG,
            bedrag=Decimal("18.26"),
        )

        controleer_levering(self.levering)

        citroenen.refresh_from_db()
        self.assertEqual(citroenen.controle_status, RegelControleStatus.GROEN)
        self.assertEqual(citroenen.netto_suggestie_g, Decimal("11000.000"))
        self.assertIsNone(citroenen.netto_gewicht_g)

    def test_prijs_soort_wordt_gecorrigeerd_als_precies_een_lezing_past(self) -> None:
        eieren = self._regel(
            ruwe_naam="Eieren bruin 90 stuk",
            hoeveelheid=Decimal("1"),
            inhoud_per_stuk=Decimal("90"),
            inhoud_eenheid="st",
            inkoopprijs=Decimal("0.58"),
            prijs_soort=PrijsSoort.PER_COLLI,
            bedrag=Decimal("52.20"),
        )

        controleer_levering(self.levering)

        eieren.refresh_from_db()
        self.assertEqual(eieren.prijs_soort, PrijsSoort.PER_STUK)
        self.assertEqual(eieren.controle_status, RegelControleStatus.GROEN)

    def test_bon_zonder_regels_blijft_onbekend(self) -> None:
        controleer_levering(self.levering)

        self.levering.refresh_from_db()
        self.assertEqual(self.levering.controle_status, BonControleStatus.ONBEKEND)
        self.assertEqual(self.levering.controle_groen, 0)

    def test_tweede_keer_draaien_geeft_hetzelfde_resultaat(self) -> None:
        self._regel()

        eerste = controleer_levering(self.levering)
        tweede = controleer_levering(self.levering)

        assert eerste is not None and tweede is not None
        self.assertEqual(eerste.status, tweede.status)
        self.assertEqual(eerste.som, tweede.som)
        self.assertEqual(eerste.verschil, tweede.verschil)

    def test_bevestigde_levering_wordt_niet_meer_gecontroleerd(self) -> None:
        self._regel()
        controleer_levering(self.levering)
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["status"])
        voor = self.levering.controle_status

        uitslag = controleer_levering(self.levering)

        self.assertIsNone(uitslag)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.controle_status, voor)

    def test_geannuleerde_levering_wordt_niet_meer_gecontroleerd(self) -> None:
        self.levering.status = LeveringStatus.GEANNULEERD
        self.levering.save(update_fields=["status"])

        self.assertIsNone(controleer_levering(self.levering))

    def test_naar_invoer_neemt_de_regelvelden_over(self) -> None:
        # De brug tussen het model en de pure rekenweg: inkoopprijs wordt prijs.
        regel = self._regel()

        invoer = naar_invoer(regel)

        self.assertEqual(invoer.ruwe_naam, "Roomboter 10 kg")
        self.assertEqual(invoer.hoeveelheid, Decimal("2"))
        self.assertEqual(invoer.stuks_per_colli, Decimal("1"))
        self.assertEqual(invoer.inhoud_per_stuk, Decimal("10"))
        self.assertEqual(invoer.inhoud_eenheid, "kg")
        self.assertEqual(invoer.prijs, Decimal("82.88"))
        self.assertEqual(invoer.prijs_soort, PrijsSoort.PER_COLLI)
        self.assertEqual(invoer.bedrag, Decimal("165.76"))
        self.assertEqual(invoer.regel_soort, RegelSoort.PRODUCT)

    def test_hercontroleer_werkt_de_bon_bij_en_ververst_de_regel(self) -> None:
        # De caller (de view) werkt verder met dit object: dat moet de nieuwe stand kennen.
        regel = self._regel(
            ruwe_naam="Eieren bruin 90 stuk",
            hoeveelheid=Decimal("1"),
            inhoud_per_stuk=Decimal("90"),
            inhoud_eenheid="st",
            inkoopprijs=Decimal("0.58"),
            prijs_soort=PrijsSoort.PER_COLLI,
            bedrag=Decimal("52.20"),
        )

        uitslag = hercontroleer(regel)

        assert uitslag is not None
        self.assertEqual(regel.controle_status, RegelControleStatus.GROEN)
        self.assertEqual(regel.prijs_soort, PrijsSoort.PER_STUK)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.controle_groen, 1)


class ControleNaCorrectieTests(MadeFlowTestCase):
    """Na een correctie van de bakker moet de bon-status meteen kloppen."""

    def setUp(self) -> None:
        super().setUp()
        self.levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=Supplier.objects.create(tenant=self.tenant, name="BD-Totaal correctie"),
            totaalbedrag=Decimal("52.20"),
        )
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Eieren bruin 90 stuk",
            hoeveelheid=Decimal("1"),
            eenheid="doos",
            inhoud_per_stuk=Decimal("90"),
            inhoud_eenheid="st",
            inkoopprijs=Decimal("82.88"),
            prijs_soort=PrijsSoort.PER_STUK,
            bedrag=Decimal("52.20"),
        )
        controleer_levering(self.levering)

    def test_de_bon_staat_eerst_rood(self) -> None:
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.controle_status, BonControleStatus.ROOD)

    def test_prijs_corrigeren_maakt_de_bon_rond(self) -> None:
        set_regel_inhoud(
            self.regel,
            inhoud_per_stuk=Decimal("90"),
            inhoud_eenheid="st",
            inkoopprijs=Decimal("0.58"),
            prijs_soort=PrijsSoort.PER_STUK,
            stuks_per_colli=None,
        )

        self.levering.refresh_from_db()
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.controle_status, RegelControleStatus.GROEN)
        self.assertEqual(self.levering.controle_status, BonControleStatus.ROND)

    def test_naam_en_aantal_corrigeren_draait_de_controle_opnieuw(self) -> None:
        corrigeer_regel(
            self.regel, ruwe_naam="Scharreleieren", hoeveelheid=Decimal("2"), eenheid="doos"
        )

        self.levering.refresh_from_db()
        # 2 dozen x 90 x 82,88 klopt nog steeds niet met 52,20: rood blijft rood.
        self.assertEqual(self.levering.controle_status, BonControleStatus.ROOD)
        self.assertEqual(self.levering.controle_rood, 1)

    def test_regel_verwijderen_rekent_de_bon_opnieuw_na(self) -> None:
        verwijder_regel(self.regel)

        self.levering.refresh_from_db()
        # Geen regels meer: er valt niets te controleren, dus niet stil "rond".
        self.assertEqual(self.levering.controle_status, BonControleStatus.ONBEKEND)
        self.assertEqual(self.levering.controle_rood, 0)


class FoutLabelWordtGewistTests(MadeFlowTestCase):
    """Een prijs-soort die aantoonbaar niet rondrekent mag niet in het prijsgeheugen landen."""

    def setUp(self) -> None:
        super().setUp()
        self.levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=Supplier.objects.create(tenant=self.tenant, name="BD-Totaal label"),
            totaalbedrag=Decimal("82.88"),
        )
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Roomboter 10 kg",
            hoeveelheid=Decimal("1"),
            eenheid="doos",
            stuks_per_colli=Decimal("1"),
            inhoud_per_stuk=Decimal("10"),
            inhoud_eenheid="kg",
            inkoopprijs=Decimal("82.88"),
            prijs_soort=PrijsSoort.PER_KG,
            bedrag=Decimal("82.88"),
        )

    def test_de_foute_soort_wordt_van_de_regel_gehaald(self) -> None:
        controleer_levering(self.levering)

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.prijs_soort, "")
        self.assertEqual(self.regel.controle_status, RegelControleStatus.GROEN)

    def test_het_prijsgeheugen_leert_niets_van_zo_n_regel(self) -> None:
        # learn_prijzen slaat een regel zonder soort over: liever geen ijkpunt dan een fout.
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="Roomboter label")
        self.regel.ingredient = ingredient
        self.regel.save(update_fields=["ingredient"])
        supplier = self.levering.supplier
        assert supplier is not None
        alias = SupplierIngredientAlias.objects.create(
            supplier=supplier,
            ruwe_naam_norm=canonieke_sleutel("Roomboter 10 kg"),
            ingredient=ingredient,
        )
        controleer_levering(self.levering)
        self.regel.refresh_from_db()

        learn_prijzen(self.levering)

        alias.refresh_from_db()
        self.assertIsNone(alias.laatste_prijs)
