"""Tests voor de pakbon-review-endpoints (sourcing C6a): wachtrij, koppel, bevestig."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    BonControleStatus,
    Levering,
    Leveringsregel,
    LeveringStatus,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.pakbon_normalize import canonieke_sleutel


class PakbonReviewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba C6")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="C6 bloem")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        self.regel = Leveringsregel.objects.create(levering=self.levering, ruwe_naam="Bloem 25kg")

    def test_wachtrij_lists_concept_leveringen(self) -> None:
        resp = self.client.get(reverse("sourcing:pakbon_wachtrij"))

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["leveringen"]), 1)
        self.assertEqual(data["leveringen"][0]["regels"][0]["ruwe_naam"], "Bloem 25kg")

    def test_wachtrij_excludes_bevestigd(self) -> None:
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["status"])

        resp = self.client.get(reverse("sourcing:pakbon_wachtrij"))

        self.assertEqual(len(resp.json()["leveringen"]), 0)

    def test_wachtrij_json_includes_action_urls(self) -> None:
        # De server bezit de actie-URLs: het controlescherm bouwt zelf geen paden.
        resp = self.client.get(reverse("sourcing:pakbon_wachtrij"))

        levering = resp.json()["leveringen"][0]
        self.assertEqual(
            levering["bevestig_url"],
            reverse("sourcing:pakbon_bevestig", args=[self.levering.id]),
        )
        self.assertEqual(
            levering["regels"][0]["koppel_url"],
            reverse("sourcing:pakbon_regel_koppel", args=[self.levering.id, self.regel.id]),
        )
        self.assertEqual(
            levering["regels"][0]["correctie_url"],
            reverse("sourcing:pakbon_regel_correctie", args=[self.levering.id, self.regel.id]),
        )
        self.assertEqual(
            levering["regels"][0]["verwijder_url"],
            reverse("sourcing:pakbon_regel_verwijder", args=[self.levering.id, self.regel.id]),
        )

    def test_wachtrij_page_renders(self) -> None:
        resp = self.client.get(reverse("sourcing:pakbon_wachtrij_page"))

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "sourcing/pakbon_wachtrij.html")
        self.assertContains(resp, reverse("sourcing:pakbon_leveringen_page"))

    def test_wachtrij_page_renders_upload_control(self) -> None:
        # C4c: de upload-voordeur (camera-knop) staat op de pagina en wijst naar het endpoint.
        resp = self.client.get(reverse("sourcing:pakbon_wachtrij_page"))

        self.assertContains(resp, 'capture="environment"')
        self.assertContains(resp, reverse("sourcing:pakbon_upload"))

    def test_wachtrij_page_renders_reading_state(self) -> None:
        # C4c-fix: een nog-niet-gelezen pakbon toont een "wordt gelezen"-staat
        # (geen verwarrende lege bevestig-kaart) en ververst zichzelf via de poll.
        resp = self.client.get(reverse("sourcing:pakbon_wachtrij_page"))

        self.assertContains(resp, "Wordt gelezen")

    def test_wachtrij_page_renders_bontabel(self) -> None:
        # Bon-tabel: compacte leesregels (Geleverd/Netto-kolommen) + AI-voorstel
        # accepteren op de rij + één Wijzig (potlood) dat het edit-paneel opent
        # (koppelen/inhoud/prijs/bio samen).
        resp = self.client.get(reverse("sourcing:pakbon_wachtrij_page"))

        self.assertContains(resp, "pb-tabel")  # de compacte bon-tabel
        self.assertContains(resp, "geleverdLabel(regel)")  # kolom Geleverd
        self.assertContains(resp, "accepteerSuggestie(regel)")  # AI-voorstel een-tik
        self.assertContains(resp, "wijzig(regel)")  # één Wijzig-knop (potlood)
        self.assertContains(resp, "slaCorrectieOp(regel)")  # naam/aantal/inhoud opslaan
        self.assertContains(resp, 'x-model="regel.inhoud_per_stuk"')
        # Het middelste niveau ("6x1 ltr") moet in het paneel staan: zonder dit veld stuurde
        # opslaan het niet mee en wiste de server het (72 liter werd 12 liter).
        self.assertContains(resp, 'x-model="regel.stuks_per_colli"')
        self.assertContains(resp, "toggleBio(regel)")  # bio aan/uit
        self.assertContains(resp, "verwijderRegel(lev, regel)")  # fout gelezen regel weg

    def test_regel_dict_eenheid_is_massa(self) -> None:
        # C6: de read-side vlag stuurt de read-only-rij; via to_grams (1 bron).
        Leveringsregel.objects.create(levering=self.levering, ruwe_naam="Spelt", eenheid="kg")
        Leveringsregel.objects.create(levering=self.levering, ruwe_naam="Dozen", eenheid="stuks")

        regels = self.client.get(reverse("sourcing:pakbon_wachtrij")).json()["leveringen"][0][
            "regels"
        ]
        by_naam = {r["ruwe_naam"]: r["eenheid_is_massa"] for r in regels}
        self.assertTrue(by_naam["Spelt"])  # kg -> al massa
        self.assertFalse(by_naam["Dozen"])  # stuks -> niet massa
        self.assertFalse(by_naam["Bloem 25kg"])  # geen eenheid (setUp-regel) -> niet massa

    def test_hoeveelheid_leesbaar_nl(self) -> None:
        # DecimalField bewaart met 3 decimalen; '25.000' leest in NL als 25000.
        heel = Leveringsregel.objects.create(
            levering=self.levering, ruwe_naam="Tarwebloem", hoeveelheid=Decimal("25.000")
        )
        half = Leveringsregel.objects.create(
            levering=self.levering, ruwe_naam="Gist", hoeveelheid=Decimal("0.500")
        )

        regels = self.client.get(reverse("sourcing:pakbon_wachtrij")).json()["leveringen"][0][
            "regels"
        ]
        by_id = {r["id"]: r["hoeveelheid"] for r in regels}
        self.assertEqual(by_id[heel.id], "25")
        self.assertEqual(by_id[half.id], "0,5")
        self.assertIsNone(by_id[self.regel.id])  # geen hoeveelheid -> None (fail-closed)

    def test_koppel_sets_ingredient_and_learns_alias(self) -> None:
        url = reverse("sourcing:pakbon_regel_koppel", args=[self.levering.id, self.regel.id])

        resp = self.client.post(
            url,
            data=json.dumps({"ingredient_id": self.ingredient.id}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.ingredient, self.ingredient)
        self.assertTrue(SupplierIngredientAlias.objects.filter(supplier=self.supplier).exists())

    def test_koppel_rejects_unknown_ingredient(self) -> None:
        url = reverse("sourcing:pakbon_regel_koppel", args=[self.levering.id, self.regel.id])

        resp = self.client.post(
            url, data=json.dumps({"ingredient_id": 999999}), content_type="application/json"
        )

        self.assertEqual(resp.status_code, 400)

    def test_bevestig_sets_status(self) -> None:
        self.levering.controle_status = BonControleStatus.ROND
        self.levering.save(update_fields=["controle_status"])
        resp = self.client.post(reverse("sourcing:pakbon_bevestig", args=[self.levering.id]))

        self.assertEqual(resp.status_code, 200)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)

    def test_bevestig_unknown_levering_is_404(self) -> None:
        resp = self.client.post(reverse("sourcing:pakbon_bevestig", args=[999999]))

        self.assertEqual(resp.status_code, 404)

    def test_bevestig_grens_geeft_409_met_redenen(self) -> None:
        # Bon nog niet gecontroleerd (grens 1): niet bevestigen, wel "toch" aanbieden.
        resp = self.client.post(reverse("sourcing:pakbon_bevestig", args=[self.levering.id]))

        self.assertEqual(resp.status_code, 409)
        data = resp.json()
        self.assertTrue(data["toch_mogelijk"])
        self.assertTrue(data["redenen"])
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.CONCEPT)

    def test_bevestig_toch_zonder_reden_is_400(self) -> None:
        resp = self.client.post(
            reverse("sourcing:pakbon_bevestig", args=[self.levering.id]), data={"toch": "true"}
        )

        self.assertEqual(resp.status_code, 400)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.CONCEPT)

    def test_bevestig_andere_tenant_is_404(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij bevestig",
            slug="other-bevestig",
            domain="other-bevestig.test",
            domain_verified=True,
        )
        other = Levering.objects.create(tenant=other_tenant, controle_status=BonControleStatus.ROND)

        resp = self.client.post(reverse("sourcing:pakbon_bevestig", args=[other.id]))

        self.assertEqual(resp.status_code, 404)
        other.refresh_from_db()
        self.assertEqual(other.status, LeveringStatus.CONCEPT)

    def test_leveringen_overzicht_toont_concept_bevestigd_en_mislukt(self) -> None:
        bevestigd = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            status=LeveringStatus.BEVESTIGD,
        )
        Leveringsregel.objects.create(
            levering=bevestigd,
            ruwe_naam="Gekoppelde bloem",
            ingredient=self.ingredient,
        )
        Levering.objects.create(
            tenant=self.tenant,
            status=LeveringStatus.MISLUKT,
            leesfout="Geen pakbon gevonden.",
        )

        resp = self.client.get(reverse("sourcing:pakbon_leveringen_page"))

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "sourcing/pakbon_leveringen.html")
        self.assertContains(resp, "Meneba C6")
        self.assertContains(resp, "Bevestigd")
        self.assertContains(resp, "Mislukt")
        self.assertContains(resp, "Geen pakbon gevonden.")
        self.assertContains(resp, "1 open")
        self.assertContains(resp, "0 open")

    def test_leveringen_overzicht_is_tenant_scoped(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij overzicht",
            slug="other-overzicht",
            domain="other-overzicht.test",
            domain_verified=True,
        )
        other_supplier = Supplier.objects.create(tenant=other_tenant, name="Vreemde leverancier")
        Levering.objects.create(tenant=other_tenant, supplier=other_supplier)

        resp = self.client.get(reverse("sourcing:pakbon_leveringen_page"))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Meneba C6")
        self.assertNotContains(resp, "Vreemde leverancier")


class PakbonRegelInhoudTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders C4v")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="C4v bio bloem")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Tarwebloem BIO 25kg",
            hoeveelheid=Decimal("12"),
            eenheid="stuks",
            ingredient=self.ingredient,
        )

    def _url(self, regel: Leveringsregel) -> str:
        return reverse("sourcing:pakbon_regel_inhoud", args=[regel.levering_id, regel.pk])

    def test_inhoud_sets_netto_and_learns_op_alias(self) -> None:
        resp = self.client.post(
            self._url(self.regel),
            data=json.dumps({"inhoud_per_stuk": "25", "inhoud_eenheid": "kg"}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.netto_gewicht_g, Decimal("300000"))  # 12 x 25 kg
        alias = SupplierIngredientAlias.objects.get(supplier=self.supplier)
        self.assertEqual(alias.inhoud_per_stuk, Decimal("25"))
        self.assertEqual(alias.inhoud_eenheid, "kg")
        self.assertEqual(resp.json()["netto_gewicht_g"], "300000.000")

    def test_inhoud_met_stuks_per_colli_houdt_het_middelste_niveau(self) -> None:
        # De payload zoals het wijzig-paneel hem sinds de fix stuurt: 12 dozen van 6 pakken
        # van 0,5 kg. Het paneel stuurde ``stuks_per_colli`` eerder niet mee, waarna de
        # server het leeg schreef en hier 6 kg in plaats van 36 kg in de massabalans kwam.
        resp = self.client.post(
            self._url(self.regel),
            data=json.dumps(
                {"stuks_per_colli": "6", "inhoud_per_stuk": "0.5", "inhoud_eenheid": "kg"}
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.stuks_per_colli, Decimal("6"))
        self.assertEqual(self.regel.netto_gewicht_g, Decimal("36000"))  # 12 x 6 x 0,5 kg
        self.assertEqual(resp.json()["stuks_per_colli"], "6")

    def test_puur_stuks_netto_null_prijs_opgeslagen(self) -> None:
        resp = self.client.post(
            self._url(self.regel),
            data=json.dumps({"inkoopprijs": "4.50", "prijs_soort": "per_stuk"}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.netto_gewicht_g)
        self.assertEqual(self.regel.inkoopprijs, Decimal("4.50"))
        self.assertEqual(self.regel.prijs_soort, "per_stuk")
        self.assertIsNone(resp.json()["netto_gewicht_g"])

    def test_ongeldige_invoer_400_geen_mutatie(self) -> None:
        # kg gekozen zonder inhoud-per-stuk -> 400 (buitendeur) en niets gemuteerd.
        resp = self.client.post(
            self._url(self.regel),
            data=json.dumps({"inhoud_eenheid": "kg"}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 400)
        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.netto_gewicht_g)
        self.assertIsNone(self.regel.inhoud_per_stuk)
        self.assertEqual(self.regel.inhoud_eenheid, "")

    def test_bio_toggle_zet_aan_en_leert_op_alias(self) -> None:
        url = reverse("sourcing:pakbon_regel_bio", args=[self.levering.id, self.regel.id])

        resp = self.client.post(
            url, data=json.dumps({"is_organic": True}), content_type="application/json"
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.regel.refresh_from_db()
        self.assertTrue(self.regel.is_organic)
        alias = SupplierIngredientAlias.objects.get(supplier=self.supplier)
        self.assertTrue(alias.is_organic)
        self.assertTrue(resp.json()["is_organic"])

    def test_bio_toggle_andere_tenant_is_404(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij bio",
            slug="other-bio",
            domain="other-bio.test",
            domain_verified=True,
        )
        other_levering = Levering.objects.create(tenant=other_tenant)
        other_regel = Leveringsregel.objects.create(levering=other_levering, ruwe_naam="Vreemd")
        url = reverse("sourcing:pakbon_regel_bio", args=[other_levering.id, other_regel.id])

        resp = self.client.post(
            url, data=json.dumps({"is_organic": True}), content_type="application/json"
        )

        self.assertEqual(resp.status_code, 404)

    def test_correctie_wijzigt_naam_aantal_en_herberekent_netto(self) -> None:
        self.regel.inhoud_per_stuk = Decimal("25")
        self.regel.inhoud_eenheid = "kg"
        self.regel.netto_gewicht_g = Decimal("300000")
        self.regel.save(update_fields=["inhoud_per_stuk", "inhoud_eenheid", "netto_gewicht_g"])
        url = reverse("sourcing:pakbon_regel_correctie", args=[self.levering.id, self.regel.id])

        resp = self.client.post(
            url,
            data=json.dumps(
                {"ruwe_naam": "Tarwebloem BIO 25kg", "hoeveelheid": "10", "eenheid": "stuks"}
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.ruwe_naam, "Tarwebloem BIO 25kg")
        self.assertEqual(self.regel.hoeveelheid, Decimal("10"))
        self.assertEqual(self.regel.netto_gewicht_g, Decimal("250000"))
        self.assertEqual(resp.json()["hoeveelheid"], "10")
        self.assertEqual(resp.json()["netto_gewicht_g"], "250000.000")

    def test_correctie_andere_tenant_is_404(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij correctie",
            slug="other-correctie",
            domain="other-correctie.test",
            domain_verified=True,
        )
        other_levering = Levering.objects.create(tenant=other_tenant)
        other_regel = Leveringsregel.objects.create(levering=other_levering, ruwe_naam="Vreemd")
        url = reverse("sourcing:pakbon_regel_correctie", args=[other_levering.id, other_regel.id])

        resp = self.client.post(
            url,
            data=json.dumps({"ruwe_naam": "Nieuw", "hoeveelheid": "1", "eenheid": "stuks"}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 404)

    def test_correctie_bevestigde_levering_is_400(self) -> None:
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["status"])
        url = reverse("sourcing:pakbon_regel_correctie", args=[self.levering.id, self.regel.id])

        resp = self.client.post(
            url,
            data=json.dumps({"ruwe_naam": "Nieuw", "hoeveelheid": "1", "eenheid": "stuks"}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 400)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.ruwe_naam, "Tarwebloem BIO 25kg")

    def test_verwijder_regel(self) -> None:
        url = reverse("sourcing:pakbon_regel_verwijder", args=[self.levering.id, self.regel.id])

        resp = self.client.post(url)

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.json()["deleted"])
        self.assertFalse(Leveringsregel.objects.filter(pk=self.regel.pk).exists())

    def test_verwijder_andere_tenant_is_404(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij delete",
            slug="other-delete",
            domain="other-delete.test",
            domain_verified=True,
        )
        other_levering = Levering.objects.create(tenant=other_tenant)
        other_regel = Leveringsregel.objects.create(levering=other_levering, ruwe_naam="Vreemd")
        url = reverse("sourcing:pakbon_regel_verwijder", args=[other_levering.id, other_regel.id])

        resp = self.client.post(url)

        self.assertEqual(resp.status_code, 404)
        self.assertTrue(Leveringsregel.objects.filter(pk=other_regel.pk).exists())

    def test_verwijder_bevestigde_levering_is_400(self) -> None:
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["status"])
        url = reverse("sourcing:pakbon_regel_verwijder", args=[self.levering.id, self.regel.id])

        resp = self.client.post(url)

        self.assertEqual(resp.status_code, 400)
        self.assertTrue(Leveringsregel.objects.filter(pk=self.regel.pk).exists())

    def test_andere_tenant_is_404(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij C4",
            slug="other-c4",
            domain="other-c4.test",
            domain_verified=True,
        )
        other_levering = Levering.objects.create(
            tenant=other_tenant,
            supplier=Supplier.objects.create(tenant=other_tenant, name="Vreemd"),
        )
        other_regel = Leveringsregel.objects.create(
            levering=other_levering, ruwe_naam="Vreemde bloem"
        )

        resp = self.client.post(
            self._url(other_regel),
            data=json.dumps({"inhoud_per_stuk": "25", "inhoud_eenheid": "kg"}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 404)
        other_regel.refresh_from_db()
        self.assertIsNone(other_regel.netto_gewicht_g)


class PakbonFeedbackLusTests(MadeFlowTestCase):
    """De vijf correctie-endpoints leggen vast wat er van welke waarde naar welke ging.

    Zonder die voor/na kan niemand meten hoe vaak het model een veld fout leest: de
    audit-log zei alleen dát er iets gecorrigeerd werd (``changes`` was altijd ``{}``).
    """

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal feedback")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Scharrelei")
        self.ander_ingredient = Ingredient.objects.create(tenant=self.tenant, name="Roomboter")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Eieren 90 st",
            hoeveelheid=Decimal("1"),
            eenheid="doos",
            inkoopprijs=Decimal("82.88"),
            prijs_soort="per_stuk",
        )

    def _changes(self, action: str) -> dict[str, dict[str, str | None]]:
        entry = ActivityLog.objects.get(action=action, target_id=self.regel.pk)
        changes: dict[str, dict[str, str | None]] = entry.changes
        return changes

    def _post(self, url_name: str, payload: dict[str, object]) -> Any:
        url = reverse(url_name, args=[self.levering.id, self.regel.id])
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_koppel_logt_ingredient_van_leeg_naar_naam(self) -> None:
        resp = self._post("sourcing:pakbon_regel_koppel", {"ingredient_id": self.ingredient.id})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(
            self._changes("pakbonregel_gekoppeld"),
            {"ingredient": {"old": None, "new": "Scharrelei"}},
        )

    def test_klopt_logt_alleen_de_gewijzigde_velden(self) -> None:
        resp = self._post(
            "sourcing:pakbon_regel_klopt",
            {
                "ingredient_id": self.ingredient.id,
                "is_organic": True,
                "inhoud_per_stuk": "90",
                "inhoud_eenheid": "stuks",
            },
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        changes = self._changes("pakbonregel_bevestigd")
        self.assertEqual(changes["ingredient"], {"old": None, "new": "Scharrelei"})
        self.assertEqual(changes["is_organic"], {"old": "False", "new": "True"})
        self.assertEqual(changes["inhoud_per_stuk"], {"old": None, "new": "90.000"})
        # netto blijft None (stuks is geen massa-eenheid) en staat er dus niet in.
        self.assertNotIn("netto_gewicht_g", changes)

    def test_inhoud_logt_prijs_van_oud_naar_nieuw(self) -> None:
        # De verschoven prijs uit de praktijk: 82,88 per doos gelezen, 0,58 per ei bedoeld.
        resp = self._post(
            "sourcing:pakbon_regel_inhoud",
            {"inkoopprijs": "0.58", "prijs_soort": "per_stuk"},
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        changes = self._changes("pakbonregel_inhoud_gewijzigd")
        self.assertEqual(changes["inkoopprijs"], {"old": "82.88", "new": "0.58"})
        # prijs_soort was al per_stuk: een ongewijzigd veld staat er niet in.
        self.assertNotIn("prijs_soort", changes)

    def test_bio_logt_van_false_naar_true(self) -> None:
        resp = self._post("sourcing:pakbon_regel_bio", {"is_organic": True})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(
            self._changes("pakbonregel_bio_gewijzigd"),
            {"is_organic": {"old": "False", "new": "True"}},
        )

    def test_correctie_logt_naam_en_aantal(self) -> None:
        resp = self._post(
            "sourcing:pakbon_regel_correctie",
            {"ruwe_naam": "Scharreleieren", "hoeveelheid": "2", "eenheid": "doos"},
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        changes = self._changes("pakbonregel_gecorrigeerd")
        self.assertEqual(changes["ruwe_naam"], {"old": "Eieren 90 st", "new": "Scharreleieren"})
        self.assertEqual(changes["hoeveelheid"], {"old": "1.000", "new": "2.000"})
        self.assertNotIn("eenheid", changes)

    def test_correctie_zonder_wijziging_logt_leeg_dict(self) -> None:
        # Geen valse "van/naar": dezelfde waarden opsturen levert een lege delta.
        resp = self._post(
            "sourcing:pakbon_regel_correctie",
            {"ruwe_naam": "Eieren 90 st", "hoeveelheid": "1", "eenheid": "doos"},
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._changes("pakbonregel_gecorrigeerd"), {})

    def test_bio_zonder_wijziging_logt_leeg_dict(self) -> None:
        resp = self._post("sourcing:pakbon_regel_bio", {"is_organic": False})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._changes("pakbonregel_bio_gewijzigd"), {})

    def test_wachtrij_json_bevat_geen_ai_respons(self) -> None:
        # De ruwe AI-respons is intern: hij staat in geen enkel review-antwoord.
        self.levering.ai_respons = {"leverancier": "BD-Totaal", "geheim": "intern"}
        self.levering.prompt_versie = "2026-06-18a"
        self.levering.save(update_fields=["ai_respons", "prompt_versie"])

        resp = self.client.get(reverse("sourcing:pakbon_wachtrij"))

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("ai_respons", resp.content.decode())
        self.assertNotIn("intern", resp.content.decode())


class PakbonRegelSoortTests(MadeFlowTestCase):
    """Kostenregels en emballage: geen ingredient, wel op de bon."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal soort")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Veilingkrat groot",
            hoeveelheid=Decimal("7"),
            eenheid="stuks",
        )

    def _url(self, regel: Leveringsregel) -> str:
        return reverse("sourcing:pakbon_regel_soort", args=[regel.levering_id, regel.pk])

    def _post(self, soort: str, regel: Leveringsregel | None = None) -> Any:
        doel = regel if regel is not None else self.regel
        return self.client.post(
            self._url(doel),
            data=json.dumps({"regel_soort": soort}),
            content_type="application/json",
        )

    def test_regel_als_emballage_markeren(self) -> None:
        resp = self._post("emballage")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.regel_soort, "emballage")
        self.assertEqual(resp.json()["regel_soort"], "emballage")

    def test_de_wijziging_wordt_gelogd_met_voor_en_na(self) -> None:
        self._post("kosten")

        entry = ActivityLog.objects.get(
            action="pakbonregel_soort_gewijzigd", target_id=self.regel.pk
        )
        self.assertEqual(entry.changes["regel_soort"], {"old": "product", "new": "kosten"})

    def test_terug_naar_product_maakt_de_regel_weer_koppelbaar(self) -> None:
        self._post("kosten")
        self._post("product")

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.regel_soort, "product")

    def test_onbekende_soort_is_400(self) -> None:
        resp = self._post("statiegeld")

        self.assertEqual(resp.status_code, 400)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.regel_soort, "product")

    def test_bevestigde_levering_is_400(self) -> None:
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["status"])

        resp = self._post("kosten")

        self.assertEqual(resp.status_code, 400)

    def test_regel_van_een_andere_tenant_is_404(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere bakker soort",
            slug="andere-soort",
            domain="andere-soort.test",
            domain_verified=True,
        )
        other_levering = Levering.objects.create(
            tenant=other_tenant,
            supplier=Supplier.objects.create(tenant=other_tenant, name="Vreemd soort"),
        )
        other_regel = Leveringsregel.objects.create(
            levering=other_levering, ruwe_naam="Vreemde krat"
        )

        resp = self._post("kosten", regel=other_regel)

        self.assertEqual(resp.status_code, 404)
        other_regel.refresh_from_db()
        self.assertEqual(other_regel.regel_soort, "product")

    def test_een_kostenregel_telt_niet_mee_in_de_open_taken(self) -> None:
        self._post("kosten")

        resp = self.client.get(reverse("sourcing:pakbon_leveringen_page"))

        self.assertEqual(resp.status_code, 200)
        rows = resp.context["rows"]
        self.assertEqual(rows[0]["open_taken"], 0)


class PakbonPrijsHintInJsonTests(MadeFlowTestCase):
    """Het scherm krijgt de prijs-hint als veld, en de wachtrij blijft O(1) in queries."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal jsonhint")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Roomboter jsonhint")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm=canonieke_sleutel("Roomboter 10 kg"),
            ingredient=self.ingredient,
            laatste_prijs=Decimal("82.88"),
            laatste_prijs_soort="per_colli",
            laatste_prijs_datum=self.levering.leveringsdatum,
        )

    def _regel(self, naam: str = "Roomboter 10 kg", prijs: str = "0.58") -> Leveringsregel:
        return Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam=naam,
            hoeveelheid=Decimal("1"),
            inkoopprijs=Decimal(prijs),
            prijs_soort="per_colli",
        )

    def test_de_json_toont_de_afwijking_en_de_vorige_prijs(self) -> None:
        self._regel()

        resp = self.client.get(reverse("sourcing:pakbon_wachtrij"))

        regel = resp.json()["leveringen"][0]["regels"][0]
        self.assertEqual(regel["vorige_prijs"], "82.88")
        self.assertTrue(regel["prijs_afwijking_pct"].startswith("-99"))

    def test_een_prijs_binnen_de_drempel_geeft_geen_hint_in_de_json(self) -> None:
        self._regel(prijs="85.00")

        resp = self.client.get(reverse("sourcing:pakbon_wachtrij"))

        regel = resp.json()["leveringen"][0]["regels"][0]
        self.assertIsNone(regel["prijs_afwijking_pct"])
        self.assertIsNone(regel["vorige_prijs"])

    def test_de_wachtrij_kost_niet_meer_queries_bij_meer_regels(self) -> None:
        self._regel()
        url = reverse("sourcing:pakbon_wachtrij")
        self.client.get(url)  # warm-up: de eerste request doet extra auth/sessie-queries
        with CaptureQueriesContext(connection) as een_regel:
            self.client.get(url)

        for naam in ("Penne", "Kokos", "Rietsuiker", "Amandelmeel"):
            self._regel(naam=naam)
        with CaptureQueriesContext(connection) as vijf_regels:
            self.client.get(url)

        self.assertEqual(len(een_regel), len(vijf_regels))
