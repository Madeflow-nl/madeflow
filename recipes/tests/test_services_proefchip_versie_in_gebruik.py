"""De proefchip zet de wijziging altijd tegenover de versie in gebruik, in haar eigen grammen.

De productowner "3a" (10 dec 2026). BV Speltstoetje op test: v1 heeft water 650 g; een proef met batch
1820 g, water 70 % en amandelschaafsel erbij toonde "Water 632 g -> 681 g". De 632 g was het
water van v1 omgerekend naar de schaal van de proef (650 x 0,9725). Het moet "650 g -> 681 g"
zijn, naast de chip "batch 1,770 kg -> 1,820 kg".

De test volgt het scherm: v1 in gebruik, proef maken, de getypte wijzigingen in de volgorde van
het scherm opslaan, dan de versielijst lezen zoals het versiepaneel hem leest.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from django.urls import reverse

from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.recept_in_gebruik import neem_in_gebruik
from recipes.services.recept_proef import versie_in_gebruik
from recipes.tests import test_views_recept_proef
from recipes.tests.test_services_recept_versie import VersieBasis


def _w(veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any) -> Any:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid, **extra}


class ProefchipTegenVersieInGebruikTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.stoet = Recipe.objects.create(tenant=self.tenant, name="V-speltstoetje")
        spelt = Ingredient.objects.create(tenant=self.tenant, name="V-spelt", category="meel")
        zout = Ingredient.objects.create(tenant=self.tenant, name="V-zout", category="overig")
        pistache = Ingredient.objects.create(tenant=self.tenant, name="V-pistache")
        self.amandel = Ingredient.objects.create(tenant=self.tenant, name="V-amandel")
        RecipeIngredient.objects.create(
            recipe=self.stoet,
            ingredient=spelt,
            percentage=Decimal("100"),
            amount_grams=Decimal("1000"),
            is_flour=True,
        )
        self.waterregel_stoet = RecipeIngredient.objects.create(
            recipe=self.stoet,
            ingredient=self.water,
            percentage=Decimal("65"),
            amount_grams=Decimal("650"),
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.stoet,
            ingredient=zout,
            percentage=Decimal("2"),
            amount_grams=Decimal("20"),
            display_order=2,
        )
        RecipeIngredient.objects.create(
            recipe=self.stoet,
            ingredient=pistache,
            percentage=Decimal("10"),
            amount_grams=Decimal("100"),
            display_order=3,
        )
        # Zoals BV Speltstoetje op test: in % van het meel, batch 1770 g.
        Recipe.objects.filter(pk=self.stoet.pk).update(rekenwijze="pct", batch_g=Decimal("1770"))
        self.stoet.refresh_from_db()

    def _post(self, naam: str, args: list[int], body: dict[str, Any]) -> Any:
        return test_views_recept_proef.ProefApiTests._post(cast(Any, self), naam, args, body)

    def _proef_met_meer_water(self, naam: str = "BV meer water") -> dict[str, Any]:
        r = self._post("api_proef_maken", [self.stoet.pk], {"naam": naam})
        self.assertEqual(r.status_code, 200, r.content)
        proef = dict(r.json())
        getypt = [
            _w("regel", self.waterregel_stoet.pk, "70", "pct"),
            _w("nieuwe_regel", "nieuw-1", "50", "g", ingredient=self.amandel.pk),
            _w("batch", "", "1820", "g"),
        ]
        body = {"geladen_bijgewerkt": proef["bijgewerkt"], "wijzigingen": getypt}
        r = self._post("api_proef_opslaan", [self.stoet.pk, proef["id"]], body)
        self.assertEqual(r.status_code, 200, r.content)
        return proef

    def _chips(self, versie_id: int) -> dict[str, dict[str, Any]]:
        url = reverse("recipes:api_recept_versies", args=[self.stoet.pk])
        versies = self.client.get(url).json()["versies"]
        versie = next(v for v in versies if v["id"] == versie_id)
        return {w["naam"] or w["veld"]: w for w in versie["wijzigingen"]}

    def test_water_staat_met_de_grammen_van_de_versie_in_gebruik(self) -> None:
        proef = self._proef_met_meer_water()

        chips = self._chips(proef["id"])

        water = chips["V-water"]
        self.assertEqual(Decimal(water["gram_oud"]), Decimal("650"))
        self.assertAlmostEqual(float(water["gram_nieuw"]), 680.77, delta=0.5)
        self.assertIn("V-amandel", chips)
        # De regels die alleen meeschaalden met de nieuwe batch noemt de batchchip al.
        self.assertNotIn("V-spelt", chips)
        self.assertNotIn("V-zout", chips)

    def test_neemt_een_andere_versie_het_over_dan_volgt_de_chip(self) -> None:
        """Gaat er een andere versie in gebruik, dan vergelijkt een open proef met die versie."""
        proef = self._proef_met_meer_water()
        tweede = self._proef_met_meer_water("BV nog meer water")
        neem_in_gebruik(self._versie(tweede["id"]))
        self.assertEqual(versie_in_gebruik(self.stoet).pk, tweede["id"])

        # De eerste proef is nu gelijk aan de versie in gebruik: niets meer te melden.
        self.assertEqual(self._chips(proef["id"]), {})

    def _versie(self, versie_id: int) -> Any:
        return self.stoet.versions.get(pk=versie_id)

    def test_commando_ververst_een_chip_van_voor_de_fix(self) -> None:
        """Chips die vóór de fix zijn opgeslagen, stonden op de schaal van de proef."""
        from io import StringIO

        from django.core.management import call_command

        proef = self._proef_met_meer_water()
        versie = self._versie(proef["id"])
        oud = [dict(w) for w in versie.wijzigingen]
        for w in oud:
            if w["naam"] == "V-water":
                w["gram_oud"] = "632.14"
        versie.wijzigingen = oud
        versie.save(update_fields=["wijzigingen"])

        call_command("recept_proefchips_verversen", stdout=StringIO())
        self.assertEqual(self._chips(proef["id"])["V-water"]["gram_oud"], "632.14")

        call_command("recept_proefchips_verversen", "--opslaan", stdout=StringIO())
        self.assertEqual(Decimal(self._chips(proef["id"])["V-water"]["gram_oud"]), Decimal("650"))

    def test_ververs_open_proeven_laat_een_kloppende_chip_staan(self) -> None:
        from recipes.services.recept_proef import ververs_open_proeven

        self._proef_met_meer_water()

        self.assertEqual(ververs_open_proeven(self.stoet), 0)
