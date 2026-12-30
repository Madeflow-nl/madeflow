"""Voorstel voor een nieuw ingrediënt: bestaat, bedoel-je, herkenning en NEVO (alleen exact)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient
from recipes.services.ingredient_voorstel import (
    bedoel_suggesties,
    maak_voorstel,
    melding_zeker_ontbreekt,
    normaliseer_naam,
    zekere_aanvulling,
)

VOORSTEL = "/recipes/api/ingredients/voorstel/"


class VoorstelTests(TwoTenantTestCase):
    def _voorstel(self, naam: str) -> dict[str, Any]:
        resp = self.client.get(VOORSTEL, {"name": naam})
        self.assertEqual(resp.status_code, 200)
        data: dict[str, Any] = resp.json()
        return data

    def test_te_korte_naam_geeft_een_leeg_voorstel(self) -> None:
        data = self._voorstel("a")
        self.assertIsNone(data["bestaat"])
        self.assertEqual(data["allergens"], [])

    def test_exacte_naam_bestaat_hoofdletterongevoelig(self) -> None:
        ing = Ingredient.objects.create(tenant=self.tenant, name="Manitobabloem")
        data = self._voorstel("manitobabloem")
        self.assertEqual(data["bestaat"]["id"], ing.pk)
        self.assertEqual(data["bestaat"]["name"], "Manitobabloem")
        self.assertIsNone(data["bedoel"])

    def test_bestaand_ingredient_draagt_soort_allergenen_en_prijs_voor_de_regel(self) -> None:
        """Het scherm koppelt de regel met deze velden; zonder categorie telt bloem niet als meel."""
        ing = Ingredient.objects.create(
            tenant=self.tenant,
            name="Manitobabloem",
            category="bloem",
            allergens=["gluten"],
            cost_per_kg=Decimal("1.25"),
        )
        for naam, sleutel in (("manitobabloem", "bestaat"), ("Manitoba bloem", "bedoel")):
            gevonden = self._voorstel(naam)[sleutel]
            self.assertEqual(
                gevonden,
                {
                    "id": ing.pk,
                    "name": "Manitobabloem",
                    "category": "bloem",
                    "allergens": ["gluten"],
                    "cost_per_kg": "1.25",
                },
            )

    def test_bijna_gelijke_naam_vraagt_bedoel_je(self) -> None:
        ing = Ingredient.objects.create(tenant=self.tenant, name="Manitobabloem")
        data = self._voorstel("Manitoba bloem")
        self.assertIsNone(data["bestaat"])
        self.assertEqual(data["bedoel"]["id"], ing.pk)
        self.assertEqual(data["bedoel"]["name"], "Manitobabloem")

    def test_streepje_en_meervoud_tellen_als_gelijk(self) -> None:
        ing = Ingredient.objects.create(tenant=self.tenant, name="Walnoot-stukjes")
        self.assertEqual(self._voorstel("walnootstukje")["bedoel"]["id"], ing.pk)
        self.assertEqual(self._voorstel("Walnoot stukjes")["bedoel"]["id"], ing.pk)

    def test_naam_die_erin_zit_wordt_gesuggereerd(self) -> None:
        """Klikronde de productowner 8 dec 2026: 'Manitoba' kan 'Manitobabloem T65' zijn; de bakker kiest."""
        ing = Ingredient.objects.create(tenant=self.tenant, name="Manitobabloem T65")
        self.assertEqual(self._voorstel("Manitoba")["bedoel"]["id"], ing.pk)

    def test_tot_drie_suggesties_sterkste_eerst(self) -> None:
        """Enkelvoud/meervoud, dan tikfout (gelijk: op naam), dan 'zit erin'; hooguit drie."""
        mv = Ingredient.objects.create(tenant=self.tenant, name="Pistaches")
        tik = Ingredient.objects.create(tenant=self.tenant, name="Pistage")
        kern = Ingredient.objects.create(tenant=self.tenant, name="Pistachekern")
        Ingredient.objects.create(tenant=self.tenant, name="Pistachepasta")
        data = self._voorstel("Pistache")
        self.assertEqual([b["id"] for b in data["bedoel_lijst"]], [mv.pk, kern.pk, tik.pk])
        self.assertEqual(data["bedoel"]["id"], mv.pk)

    def test_bedoel_suggesties_direct_op_een_lijst(self) -> None:
        """De pure functie: zonder database-filter, op de lijst die maak_voorstel meegeeft."""
        lijst = [
            Ingredient(pk=1, tenant=self.tenant, name="Roomboter"),
            Ingredient(pk=2, tenant=self.tenant, name="Suiker"),
        ]
        self.assertEqual([b["id"] for b in bedoel_suggesties("boter", lijst)], [1])
        self.assertEqual(bedoel_suggesties("zout", lijst), [])

    def test_tikfout_wordt_gesuggereerd(self) -> None:
        ing = Ingredient.objects.create(tenant=self.tenant, name="Kristalsuiker")
        self.assertEqual(self._voorstel("Kristalsuikr")["bedoel_lijst"][0]["id"], ing.pk)

    def test_korte_naam_past_niet_op_alles(self) -> None:
        """'ei' zit in veel namen; 'zit erin' telt pas vanaf vier letters."""
        Ingredient.objects.create(tenant=self.tenant, name="Eiwitpoeder")
        Ingredient.objects.create(tenant=self.tenant, name="Kleine rozijnen")
        self.assertEqual(self._voorstel("ei")["bedoel_lijst"], [])

    def test_gearchiveerde_naam_is_bezet_en_geen_suggestie(self) -> None:
        Ingredient.objects.create(tenant=self.tenant, name="Roomboter (oud)", is_active=False)
        Ingredient.objects.create(tenant=self.tenant, name="Roomboter", is_active=False)
        oud_ids = set(
            Ingredient.objects.filter(tenant=self.tenant, is_active=False).values_list(
                "pk", flat=True
            )
        )
        data = self._voorstel("roomboter")
        self.assertEqual(data["gearchiveerd"], "Roomboter")
        self.assertIsNone(data["bestaat"])
        self.assertFalse(oud_ids & {b["id"] for b in data["bedoel_lijst"]})

    def test_nieuw_met_gearchiveerde_naam_geeft_een_gewone_melding(self) -> None:
        """Geen 500 en niet stil het gearchiveerde koppelen (manager 8 dec 2026)."""
        oud = Ingredient.objects.create(tenant=self.tenant, name="Roomboter", is_active=False)
        resp = self.client.post(
            "/recipes/api/ingredients/create/",
            data={"name": "Roomboter", "category": "vet"},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("gearchiveerd ingrediënt met de naam Roomboter", resp.json()["error"])
        self.assertEqual(
            Ingredient.objects.filter(tenant=self.tenant, name__iexact="roomboter").count(), 1
        )
        oud.refresh_from_db()
        self.assertFalse(oud.is_active)

    def test_bedoel_kijkt_alleen_naar_actieve_ingredienten_van_deze_tenant(self) -> None:
        Ingredient.objects.create(tenant=self.other_tenant, name="Manitobabloem")
        Ingredient.objects.create(tenant=self.tenant, name="Manitobabloem", is_active=False)
        self.assertIsNone(self._voorstel("Manitoba bloem")["bedoel"])

    def test_bloem_wordt_herkend_met_gluten(self) -> None:
        data = self._voorstel("Manitoba bloem")
        self.assertEqual(data["category"], "bloem")
        self.assertTrue(data["category_herkend"])
        self.assertIn("gluten", data["allergens"])

    def test_onbekende_naam_blijft_overig_zonder_herkenning(self) -> None:
        data = self._voorstel("Tonkabonen")
        self.assertEqual(data["category"], "overig")
        self.assertFalse(data["category_herkend"])
        self.assertEqual(data["allergens"], [])
        self.assertEqual(data["vragen"], [])
        self.assertIsNone(data["nevo"])

    def test_notenmix_geeft_pinda_als_zwakke_gok(self) -> None:
        data = self._voorstel("Notenmix Jan")
        self.assertIn("nuts", data["allergens"])
        self.assertEqual([v["code"] for v in data["vragen"]], ["peanuts"])

    def test_bestaand_ingredient_krijgt_dezelfde_open_vragen(self) -> None:
        """Aanvullen vraagt het voorstel van een bestaand ingrediënt; zonder de vragen bevestigde
        "bevat geen allergenen" zonder antwoord (klikproef 9 dec 2026, ronde 2)."""
        Ingredient.objects.create(tenant=self.tenant, name="Notenmix Jan")
        data = self._voorstel("Notenmix Jan")
        self.assertIsNotNone(data["bestaat"])
        self.assertEqual([v["code"] for v in data["vragen"]], ["peanuts"])

    def test_bestaand_ingredient_krijgt_de_zekere_allergenen(self) -> None:
        """Koude blik d89dfcc32 M1: Aanvullen bij een notenmix toonde geen Noten."""
        Ingredient.objects.create(tenant=self.tenant, name="Notenmix")
        data = self._voorstel("Notenmix")
        self.assertIsNotNone(data["bestaat"])
        self.assertIn("nuts", data["allergens"])
        self.assertEqual(data["zeker"], ["nuts"])

    def test_zekere_aanvulling_uit_de_naam(self) -> None:
        self.assertEqual(zekere_aanvulling("Notenmix Jan"), ["nuts"])
        self.assertEqual(zekere_aanvulling("STUDENTENHAVER"), ["nuts"])
        self.assertEqual(zekere_aanvulling("Tarwebloem"), [])

    def test_melding_zeker_ontbreekt_noemt_naam_en_allergeen(self) -> None:
        self.assertEqual(
            melding_zeker_ontbreekt("Notenmix", ["nuts"]),
            "Notenmix bevat zeker Noten. Kies dat allergeen om te bevestigen.",
        )

    def test_zwakke_gok_vraagt_niet_wat_de_naam_al_zegt(self) -> None:
        data = self._voorstel("Notenmix met pinda")
        self.assertIn("peanuts", data["allergens"])
        self.assertEqual(data["vragen"], [])

    def test_exacte_nevo_treffer_wordt_gemeld(self) -> None:
        self.assertIsNotNone(self._voorstel("Walnoot")["nevo"])

    def test_normaliseer_naam(self) -> None:
        self.assertEqual(normaliseer_naam("Manitoba bloem"), normaliseer_naam("manitoba-bloem"))

    def test_voorstel_geeft_zes_soorten_en_veertien_allergenen_voor_de_modal(self) -> None:
        data = self._voorstel("Tonkabonen")
        self.assertEqual(
            [s["code"] for s in data["soorten"]],
            ["bloem", "vloeistof", "vet", "zout", "gist_desem", "overig"],
        )
        self.assertEqual(len(data["allergen_opties"]), 14)
        self.assertTrue(all(o["label"] for o in data["allergen_opties"]))
        # ook bij een bestaand ingrediënt, want Aanvullen gebruikt dezelfde lijsten
        Ingredient.objects.create(tenant=self.tenant, name="Manitobabloem")
        self.assertEqual(len(self._voorstel("Manitobabloem")["soorten"]), 6)

    def test_voorstel_maakt_niets_aan(self) -> None:
        before = Ingredient.objects.count()
        self._voorstel("Notenmix Jan")
        maak_voorstel(self.tenant, "Tonkabonen")
        self.assertEqual(Ingredient.objects.count(), before)
