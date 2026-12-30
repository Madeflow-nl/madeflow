"""Tests voor het voorwerk van het invoerscherm: leveranciers + "zelfde als vorige keer"."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier
from sourcing.services.levering_prefill import (
    prefill_regels,
    recente_leveranciers,
    vorige_levering,
)


class RecenteLeveranciersTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = self.FIXED_NOW.date()

    def test_laatst_geleverde_leverancier_staat_vooraan(self) -> None:
        oud = Supplier.objects.create(tenant=self.tenant, name="Oude molen")
        vers = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        Levering.objects.create(
            tenant=self.tenant, supplier=oud, leveringsdatum=self.vandaag - timedelta(days=30)
        )
        Levering.objects.create(tenant=self.tenant, supplier=vers, leveringsdatum=self.vandaag)

        namen = [supplier.name for supplier in recente_leveranciers(self.tenant)]

        self.assertEqual(namen[:2], ["Landgoud", "Oude molen"])

    def test_leverancier_zonder_levering_blijft_kiesbaar(self) -> None:
        """Een nieuwe leverancier moet ook zonder historie in de chips staan."""
        Supplier.objects.create(tenant=self.tenant, name="Nieuwe molen")

        namen = [supplier.name for supplier in recente_leveranciers(self.tenant)]

        self.assertIn("Nieuwe molen", namen)

    def test_leverancier_van_andere_tenant_hoort_er_niet_bij(self) -> None:
        from core.models import Tenant

        andere = Tenant.objects.create(name="Andere bakker", slug="andere-prefill")
        Supplier.objects.create(tenant=andere, name="Vreemde molen")

        namen = [supplier.name for supplier in recente_leveranciers(self.tenant)]

        self.assertNotIn("Vreemde molen", namen)

    def test_limiet_wordt_gerespecteerd(self) -> None:
        for nummer in range(5):
            Supplier.objects.create(tenant=self.tenant, name=f"Molen {nummer}")

        self.assertEqual(len(recente_leveranciers(self.tenant, limiet=3)), 3)


class VorigeLeveringTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = self.FIXED_NOW.date()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.speltbloem = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")

    def _levering(self, datum_offset: int, status: str = LeveringStatus.BEVESTIGD) -> Levering:
        return Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag - timedelta(days=datum_offset),
            status=status,
        )

    def test_de_laatste_bevestigde_levering_wint(self) -> None:
        self._levering(30)
        recent = self._levering(6)

        self.assertEqual(vorige_levering(self.tenant, self.supplier), recent)

    def test_een_concept_telt_niet_als_voorbeeld(self) -> None:
        """Een nog ongecontroleerde levering is geen goed voorbeeld om over te nemen."""
        bevestigd = self._levering(30)
        self._levering(1, status=LeveringStatus.CONCEPT)

        self.assertEqual(vorige_levering(self.tenant, self.supplier), bevestigd)

    def test_zonder_historie_geen_voorstel(self) -> None:
        self.assertIsNone(vorige_levering(self.tenant, self.supplier))

    def test_regels_komen_terug_als_voorstel(self) -> None:
        levering = self._levering(6)
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.speltbloem,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            eenheid="zak",
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
        )

        voorstellen = prefill_regels(levering)

        self.assertEqual(len(voorstellen), 1)
        self.assertEqual(voorstellen[0].ingredient_id, self.speltbloem.pk)
        self.assertEqual(voorstellen[0].naam, "Speltbloem")
        self.assertEqual(voorstellen[0].hoeveelheid, Decimal("4"))
        self.assertEqual(voorstellen[0].inhoud_per_stuk, Decimal("25"))

    def test_gearchiveerd_ingredient_komt_niet_terug(self) -> None:
        """Een prefill mag nooit een gearchiveerd ingredient opnieuw in beeld brengen."""
        levering = self._levering(6)
        self.speltbloem.is_active = False
        self.speltbloem.save(update_fields=["is_active"])
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.speltbloem,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            eenheid="zak",
        )

        self.assertEqual(prefill_regels(levering), [])

    def test_ongekoppelde_regel_is_geen_voorstel(self) -> None:
        levering = self._levering(6)
        Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Onbekend spul", hoeveelheid=Decimal("1")
        )

        self.assertEqual(prefill_regels(levering), [])
