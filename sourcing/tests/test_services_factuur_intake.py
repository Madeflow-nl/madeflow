"""Tests voor het opslaan van een gelezen factuur, de bedragen en het overnemen ervan."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    FactuurStatus,
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
    Supplier,
)
from sourcing.services.factuur_extract import FactuurExtractie, FactuurRegel
from sourcing.services.factuur_intake import (
    apply_extractie_to_factuur,
    bereken_totalen,
    neem_prijzen_over,
    regel_bedrag,
)


def _regel(**overrides: object) -> FactuurRegel:
    velden: dict[str, object] = {
        "ruwe_naam": "Speltbloem",
        "hoeveelheid": 4.0,
        "eenheid": "zak",
        "leverdatum": None,
        "prijs": 38.5,
        "prijs_soort": "per_stuk",
        "prijs_incl_btw": True,
        "zeker": True,
    }
    velden.update(overrides)
    return FactuurRegel(**velden)  # type: ignore[arg-type]


def _extractie(**overrides: object) -> FactuurExtractie:
    velden: dict[str, object] = {
        "leverancier": "Landgoud",
        "factuurdatum": "2026-05-01",
        "factuurnummer": "2026-4471",
        "totaal": 455.7,
        "totaal_incl_btw": True,
        "leesbaar": True,
        "regels": [_regel()],
    }
    velden.update(overrides)
    return FactuurExtractie(**velden)  # type: ignore[arg-type]


class ApplyExtractieToFactuurTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_kop_en_regels_landen(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        aantal = apply_extractie_to_factuur(factuur, _extractie())

        factuur.refresh_from_db()
        self.assertEqual(aantal, 1)
        self.assertIsNotNone(factuur.supplier)
        assert factuur.supplier is not None
        self.assertEqual(factuur.supplier.name, "Landgoud")
        self.assertEqual(factuur.factuurnummer, "2026-4471")
        self.assertEqual(factuur.totaal, Decimal("455.7"))

    def test_onleesbare_factuur_levert_geen_regels(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        aantal = apply_extractie_to_factuur(factuur, _extractie(leesbaar=False, regels=[]))

        self.assertEqual(aantal, 0)
        self.assertEqual(factuur.regels.count(), 0)

    def test_opnieuw_lezen_vervangt_de_regels(self) -> None:
        """Idempotent: de worker mag herdraaien zonder dubbele regels."""
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        apply_extractie_to_factuur(factuur, _extractie())
        apply_extractie_to_factuur(factuur, _extractie())

        self.assertEqual(factuur.regels.count(), 1)

    def test_onbekende_prijs_soort_wordt_niet_overgenomen(self) -> None:
        """Een soort die we niet kennen maakt het bedrag betekenisloos."""
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        apply_extractie_to_factuur(factuur, _extractie(regels=[_regel(prijs_soort="per_pallet")]))

        self.assertEqual(factuur.regels.get().prijs_soort, "")

    def test_toekomstige_factuurdatum_blijft_de_default(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        apply_extractie_to_factuur(factuur, _extractie(factuurdatum="2029-01-01"))

        factuur.refresh_from_db()
        self.assertEqual(factuur.factuurdatum, self.FIXED_NOW.date())


class RegelBedragTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

    def _maak(self, **velden: object) -> InkoopfactuurRegel:
        basis: dict[str, object] = {"factuur": self.factuur, "ruwe_naam": "Speltbloem"}
        basis.update(velden)
        return InkoopfactuurRegel.objects.create(**basis)

    def test_stuksprijs_maal_aantal(self) -> None:
        regel = self._maak(
            hoeveelheid=Decimal("4"), prijs=Decimal("38.50"), prijs_soort=PrijsSoort.PER_STUK
        )

        self.assertEqual(regel_bedrag(regel), Decimal("154.00"))

    def test_colliprijs_maal_aantal(self) -> None:
        # Op een factuurregel is het aantal de geleverde colli: prijs x aantal.
        regel = self._maak(
            hoeveelheid=Decimal("2"), prijs=Decimal("82.88"), prijs_soort=PrijsSoort.PER_COLLI
        )

        self.assertEqual(regel_bedrag(regel), Decimal("165.76"))

    def test_regeltotaal_is_het_bedrag_zelf(self) -> None:
        regel = self._maak(
            hoeveelheid=Decimal("4"),
            prijs=Decimal("154.00"),
            prijs_soort=PrijsSoort.REGEL_TOTAAL,
        )

        self.assertEqual(regel_bedrag(regel), Decimal("154.00"))

    def test_kiloprijs_op_kilos(self) -> None:
        regel = self._maak(
            hoeveelheid=Decimal("25"),
            eenheid="kg",
            prijs=Decimal("2.00"),
            prijs_soort=PrijsSoort.PER_KG,
        )

        self.assertEqual(regel_bedrag(regel), Decimal("50.00"))

    def test_kiloprijs_op_zakken_staat_niet_vast(self) -> None:
        """Een zak laat zich niet wegen; dan liever geen bedrag dan een gegokt bedrag."""
        regel = self._maak(
            hoeveelheid=Decimal("4"),
            eenheid="zak",
            prijs=Decimal("2.00"),
            prijs_soort=PrijsSoort.PER_KG,
        )

        self.assertIsNone(regel_bedrag(regel))

    def test_prijs_zonder_soort_levert_geen_bedrag(self) -> None:
        regel = self._maak(hoeveelheid=Decimal("4"), prijs=Decimal("38.50"))

        self.assertIsNone(regel_bedrag(regel))


class TotalenEnOvernemenTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            factuurdatum=self.FIXED_NOW.date(),
            totaal=Decimal("211.00"),
        )
        self.levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.FIXED_NOW.date() - timedelta(days=3),
            status=LeveringStatus.BEVESTIGD,
        )
        self.leveringsregel = Leveringsregel.objects.create(
            levering=self.levering,
            ingredient=Ingredient.objects.get(tenant=self.tenant, name="Speltbloem"),
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            eenheid="zak",
        )

    def test_gekoppeld_en_open_staan_naast_elkaar(self) -> None:
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            leveringsregel=self.leveringsregel,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            prijs=Decimal("38.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            ruwe_naam="Sesamzaad",
            hoeveelheid=Decimal("2"),
            prijs=Decimal("28.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )

        totalen = bereken_totalen(self.factuur)

        self.assertEqual(totalen.factuurtotaal, Decimal("211.00"))
        self.assertEqual(totalen.gekoppeld, Decimal("154.00"))
        self.assertEqual(totalen.open_bedrag, Decimal("57.00"))

    def test_regel_zonder_vast_bedrag_telt_apart(self) -> None:
        """Een kloppend ogend totaal mag nooit een onbekende regel verbergen."""
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur, ruwe_naam="Onbekend", prijs=Decimal("10.00")
        )

        totalen = bereken_totalen(self.factuur)

        self.assertEqual(totalen.onbekende_regels, 1)
        self.assertEqual(totalen.gekoppeld, Decimal("0"))

    def test_prijs_landt_op_de_leveringsregel(self) -> None:
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            leveringsregel=self.leveringsregel,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            prijs=Decimal("38.50"),
            prijs_soort=PrijsSoort.PER_STUK,
            prijs_incl_btw=True,
        )

        aantal = neem_prijzen_over(self.factuur)

        self.leveringsregel.refresh_from_db()
        self.factuur.refresh_from_db()
        self.assertEqual(aantal, 1)
        self.assertEqual(self.leveringsregel.inkoopprijs, Decimal("38.50"))
        self.assertEqual(self.leveringsregel.prijs_soort, PrijsSoort.PER_STUK)
        self.assertTrue(self.leveringsregel.prijs_incl_btw)
        self.assertEqual(self.factuur.status, FactuurStatus.VERWERKT)

    def test_aantal_op_de_levering_blijft_van_de_bakker(self) -> None:
        """De factuur wint nooit stil van wat de bakker zag binnenkomen."""
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            leveringsregel=self.leveringsregel,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("9"),
            prijs=Decimal("38.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )

        neem_prijzen_over(self.factuur)

        self.leveringsregel.refresh_from_db()
        self.assertEqual(self.leveringsregel.hoeveelheid, Decimal("4.000"))

    def test_prijs_zonder_soort_landt_niet(self) -> None:
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            leveringsregel=self.leveringsregel,
            ruwe_naam="Speltbloem",
            prijs=Decimal("38.50"),
        )

        aantal = neem_prijzen_over(self.factuur)

        self.leveringsregel.refresh_from_db()
        self.assertEqual(aantal, 0)
        self.assertIsNone(self.leveringsregel.inkoopprijs)

    def test_ongekoppelde_regel_landt_niet(self) -> None:
        InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            ruwe_naam="Sesamzaad",
            hoeveelheid=Decimal("2"),
            prijs=Decimal("28.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )

        self.assertEqual(neem_prijzen_over(self.factuur), 0)


class LeverancierHoofdlettersTests(FrozenTimeMixin, MadeFlowTestCase):
    """LANDGOUD is dezelfde molen als Landgoud; anders splitst de inkoop in twee stapels."""

    def test_bestaande_leverancier_wordt_hergebruikt(self) -> None:
        bestaand = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        apply_extractie_to_factuur(factuur, _extractie(leverancier="LANDGOUD"))

        factuur.refresh_from_db()
        self.assertEqual(factuur.supplier, bestaand)
        self.assertEqual(Supplier.objects.filter(tenant=self.tenant).count(), 1)


class GrondslagEnStatusTests(FrozenTimeMixin, MadeFlowTestCase):
    """Btw-grondslag van de sommen, en wanneer een factuur 'verwerkt' mag heten."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            factuurdatum=self.FIXED_NOW.date(),
            totaal=Decimal("100.00"),
            totaal_incl_btw=True,
        )

    def _regel(self, *, incl_btw: bool) -> InkoopfactuurRegel:
        return InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("2"),
            prijs=Decimal("10.00"),
            prijs_soort=PrijsSoort.PER_STUK,
            prijs_incl_btw=incl_btw,
        )

    def test_regels_excl_naast_een_totaal_incl_valt_op(self) -> None:
        """Anders leest het btw-bedrag als een gat in de eigen invoer."""
        self._regel(incl_btw=False)

        totalen = bereken_totalen(self.factuur)

        self.assertFalse(totalen.regels_incl_btw)
        self.assertFalse(totalen.grondslag_gelijk)

    def test_zelfde_grondslag_geeft_geen_waarschuwing(self) -> None:
        self._regel(incl_btw=True)

        totalen = bereken_totalen(self.factuur)

        self.assertTrue(totalen.regels_incl_btw)
        self.assertTrue(totalen.grondslag_gelijk)

    def test_gemengde_regels_zijn_geen_grondslag(self) -> None:
        self._regel(incl_btw=True)
        self._regel(incl_btw=False)

        totalen = bereken_totalen(self.factuur)

        self.assertIsNone(totalen.regels_incl_btw)
        self.assertFalse(totalen.grondslag_gelijk)

    def test_zonder_gelande_prijzen_blijft_de_factuur_te_controleren(self) -> None:
        """Een lege factuur mag in het overzicht niet als afgerond lezen."""
        self._regel(incl_btw=True)  # niet gekoppeld, dus er landt niets

        aantal = neem_prijzen_over(self.factuur)

        self.factuur.refresh_from_db()
        self.assertEqual(aantal, 0)
        self.assertEqual(self.factuur.status, FactuurStatus.CONCEPT)
