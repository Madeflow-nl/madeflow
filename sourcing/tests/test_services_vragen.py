"""Tests voor de losse functies van de slimme controle (zie test_services_slimme_controle)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus
from sourcing.services.vragen import gewichtsvragen, onbeantwoord, prijsvragen, verwerk_btw

MAX = Decimal("400000")


class VraagFunctieTests(FrozenTimeMixin, MadeFlowTestCase):
    def _regel(self, ingredient: Ingredient, kiloprijs: str, kg: str = "10") -> Leveringsregel:
        levering = Levering.objects.create(
            tenant=self.tenant, leveringsdatum=date(2026, 5, 6), status=LeveringStatus.BEVESTIGD
        )
        return Leveringsregel.objects.create(
            levering=levering,
            ruwe_naam=ingredient.name,
            ingredient=ingredient,
            hoeveelheid=Decimal(kg),
            eenheid="kg",
            inkoopprijs=Decimal(kiloprijs),
            prijs_soort="per_kg",
        )

    def test_eerste_prijs_vraagt_alleen_als_de_factuur_niet_rond_is(self) -> None:
        regel = self._regel(Ingredient.objects.create(tenant=self.tenant, name="Proef"), "2.00")
        self.assertEqual(prijsvragen([regel]), [])
        (vraag,) = prijsvragen([regel], rond=False)
        self.assertIn("eerste prijs € 2,00", vraag.titel)
        self.assertEqual([w for w, _label in vraag.opties], ["klopt", "oud"])

        self.assertEqual(onbeantwoord([vraag], {}), [vraag])
        self.assertEqual(onbeantwoord([vraag], {vraag.sleutel: "onzin"}), [vraag])
        self.assertEqual(onbeantwoord([vraag], {vraag.sleutel: "klopt"}), [])

    def test_bewuste_nul_geeft_geen_vraag(self) -> None:
        water = Ingredient.objects.create(
            tenant=self.tenant, name="Proefwater", cost_per_kg=Decimal("0")
        )
        self.assertEqual(prijsvragen([self._regel(water, "2.00")], rond=False), [])

    def test_gewicht_boven_de_grens_geeft_geen_dubbele_vraag(self) -> None:
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Proefbloem")
        self._regel(bloem, "2.00")
        zwaar = Leveringsregel(
            levering=Levering.objects.create(tenant=self.tenant),
            ingredient=bloem,
            hoeveelheid=Decimal("500"),
            eenheid="kg",
        )
        self.assertEqual(gewichtsvragen([zwaar], max_gram=MAX), [])
        zwaar.hoeveelheid = Decimal("300")
        self.assertEqual(len(gewichtsvragen([zwaar], max_gram=MAX)), 1)

    def test_verwerk_btw_raakt_alleen_het_bedoelde_ingredient(self) -> None:
        een = self._regel(Ingredient.objects.create(tenant=self.tenant, name="Een"), "2.00")
        twee = self._regel(Ingredient.objects.create(tenant=self.tenant, name="Twee"), "3.00")
        vragen = prijsvragen([een, twee], rond=False)
        antwoorden = {vragen[0].sleutel: "btw", vragen[1].sleutel: "klopt"}
        self.assertEqual(
            verwerk_btw([een, twee], antwoorden), {(een.levering_id, een.ingredient_id)}
        )
        self.assertTrue(een.prijs_incl_btw)
        self.assertFalse(twee.prijs_incl_btw)
