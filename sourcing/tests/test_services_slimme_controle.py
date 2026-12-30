"""Tests voor de slimme controle: normaal loopt door, onlogisch wacht op een tik."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient, IngredientChangeLog
from recipes.services.ingredient_crud import update_ingredient
from sourcing.models import (
    BonControleStatus,
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    Leveringsregel,
    LeveringStatus,
    Supplier,
)
from sourcing.services.factuur_intake import (
    PrijsVragen,
    factuur_rekent_rond,
    neem_prijzen_over,
)
from sourcing.services.levering_bevestigen import (
    BevestigFout,
    bevestig_levering,
    vragen_bij_levering,
)
from sourcing.services.vragen import Vraag

DAG = date(2026, 5, 6)


class SlimmeControleTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.molen = Supplier.objects.create(tenant=self.tenant, name="Molen A")
        self.molen_b = Supplier.objects.create(tenant=self.tenant, name="Molen B")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="Bloem")

    def _regel(
        self, kiloprijs: str, kg: str = "100", supplier: Supplier | None = None, **velden: object
    ) -> Leveringsregel:
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=supplier or self.molen,
            leveringsdatum=DAG,
            controle_status=BonControleStatus.ROND,
        )
        basis: dict[str, object] = {
            "levering": levering,
            "ruwe_naam": "Bloem",
            "ingredient": self.ingredient,
            "hoeveelheid": Decimal(kg),
            "eenheid": "kg",
            "inkoopprijs": Decimal(kiloprijs),
            "prijs_soort": "per_kg",
        }
        basis.update(velden)
        return Leveringsregel.objects.create(**basis)

    def _vragen(self, regel: Leveringsregel) -> list[Vraag]:
        regels = list(Leveringsregel.objects.filter(levering_id=regel.levering_id))
        return vragen_bij_levering(regel.levering, regels)

    def _accepteer(self, regel: Leveringsregel, keuze: str | None = None) -> None:
        antwoorden = {v.sleutel: keuze or v.opties[0][0] for v in self._vragen(regel)}
        bevestig_levering(regel.levering, actor=self.user, antwoorden=antwoorden)

    def _prijs(self) -> Decimal | None:
        self.ingredient.refresh_from_db()
        return self.ingredient.cost_per_kg

    def test_eerste_prijs_en_kleine_stap_lopen_vanzelf_door(self) -> None:
        for kiloprijs in ("2.00", "2.20", "1.95"):
            with self.subTest(kiloprijs=kiloprijs):
                bevestig_levering(self._regel(kiloprijs).levering, actor=self.user)
                self.assertEqual(self._prijs(), Decimal(kiloprijs))

    def test_drie_keer_zo_duur_wacht_op_de_bakker(self) -> None:
        self._accepteer(self._regel("2.00"))
        regel = self._regel("6.00")
        with self.assertRaises(BevestigFout) as fout:
            bevestig_levering(regel.levering, actor=self.user)

        self.assertFalse(fout.exception.toch_mogelijk)
        self.assertEqual(len(fout.exception.vragen), 1)
        self.assertIn("200% duurder: € 2,00 → € 6,00", fout.exception.redenen[0])
        regel.levering.refresh_from_db()
        self.assertEqual(regel.levering.status, LeveringStatus.CONCEPT)
        self.assertEqual(self._prijs(), Decimal("2.00"))

        self._accepteer(regel, "klopt")
        self.assertEqual(self._prijs(), Decimal("6.00"))
        log = ActivityLog.objects.filter(action="levering_bevestigd").latest("pk")
        self.assertIn("klopt", log.changes["antwoorden"]["new"])

    def test_wisselen_tussen_twee_molens_vraagt_maar_een_keer(self) -> None:
        self._accepteer(self._regel("2.30"))
        eerste = self._regel("2.85", supplier=self.molen_b)
        self.assertEqual(len(self._vragen(eerste)), 1)
        self._accepteer(eerste)
        for kiloprijs in ("2.30", "2.85", "2.30"):
            regel = self._regel(kiloprijs)
            self.assertEqual(self._vragen(regel), [])
            self._accepteer(regel)

    def test_oude_prijs_houden_bevestigt_zonder_kostprijs(self) -> None:
        self._accepteer(self._regel("2.00"))
        regel = self._regel("6.00")
        self._accepteer(regel, "oud")
        self.assertEqual(regel.levering.status, LeveringStatus.BEVESTIGD)
        self.assertEqual(self._prijs(), Decimal("2.00"))
        self.assertEqual(len(self._vragen(self._regel("6.00"))), 1)

    def test_handmatige_correctie_wist_het_geheugen(self) -> None:
        self._accepteer(self._regel("2.00"))
        self._accepteer(self._regel("0.34"))
        update_ingredient(self.ingredient, self.tenant, cost_per_kg=Decimal("2.00"))
        # Dezelfde foute prijs, na de dag van invullen, is weer een vraag.
        regel = self._regel("0.34")
        IngredientChangeLog.objects.update(created_at="2026-05-01T10:00:00Z")
        self.assertEqual(len(self._vragen(regel)), 1)

    def test_precies_21_procent_is_de_btw_vraag(self) -> None:
        self._accepteer(self._regel("40.08"))
        regel = self._regel("48.50")
        (vraag,) = self._vragen(regel)
        self.assertEqual(vraag.opties[0][0], "btw")
        self._accepteer(regel)
        regel.refresh_from_db()
        self.assertTrue(regel.prijs_incl_btw)
        self.assertEqual(self._prijs(), Decimal("40.08"))

    def test_9_procent_alleen_bij_dezelfde_leverancier(self) -> None:
        self._accepteer(self._regel("10.00"))
        self.assertEqual(self._vragen(self._regel("10.90", supplier=self.molen_b)), [])
        (vraag,) = self._vragen(self._regel("10.90"))
        self.assertEqual(vraag.opties[0][0], "btw")

    def test_9_procent_ook_als_de_vorige_levering_de_prijs_niet_wijzigde(self) -> None:
        update_ingredient(self.ingredient, self.tenant, cost_per_kg=Decimal("10.00"))
        IngredientChangeLog.objects.update(created_at="2026-05-01T10:00:00Z")
        self._accepteer(self._regel("10.00"))
        (vraag,) = self._vragen(self._regel("10.90"))
        self.assertEqual(vraag.opties[0][0], "btw")

    def test_bewuste_nul_met_spoor_legt_de_wachtrij_niet_plat(self) -> None:
        self._accepteer(self._regel("2.00"))
        update_ingredient(self.ingredient, self.tenant, cost_per_kg=Decimal("0.00"))
        IngredientChangeLog.objects.update(created_at="2026-05-01T10:00:00Z")
        regel = self._regel("2.00")
        self.assertEqual(self._vragen(regel), [])
        self._accepteer(regel)
        self.assertEqual(self._prijs(), Decimal("0.00"))

    def test_antwoord_geldt_alleen_voor_die_levering(self) -> None:
        self._accepteer(self._regel("2.00"))
        Leveringsregel.objects.all().delete()
        factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant, supplier=self.molen, totaal=Decimal("820.00"), totaal_incl_btw=False
        )
        for prijs in ("6.00", "2.20"):
            regel = self._regel("2.00")
            self._accepteer(regel)
            InkoopfactuurRegel.objects.create(
                factuur=factuur,
                leveringsregel=regel,
                leverdatum=DAG,
                ruwe_naam="Bloem",
                hoeveelheid=Decimal("100"),
                eenheid="kg",
                prijs=Decimal(prijs),
                prijs_soort="per_kg",
            )
        with self.assertRaises(PrijsVragen) as fout:
            neem_prijzen_over(factuur, actor=self.user)
        (vraag,) = fout.exception.vragen
        neem_prijzen_over(factuur, actor=self.user, antwoorden={vraag.sleutel: "oud"})
        self.assertEqual(self._prijs(), Decimal("2.20"))

    def test_aantal_zonder_eenheid_is_geen_gram(self) -> None:
        self._accepteer(self._regel("2.00"))
        with self.assertRaises(BevestigFout) as fout:
            bevestig_levering(self._regel("2.00", kg="4", eenheid="").levering, actor=self.user)
        self.assertIn("het gewicht is onbekend", fout.exception.redenen[0])

    def test_gewicht_ver_buiten_eerder_is_een_vraag(self) -> None:
        self._accepteer(self._regel("2.00", kg="25"))
        self.assertEqual(self._vragen(self._regel("2.00", kg="125")), [])
        for kg in ("250", "0.025"):
            with self.subTest(kg=kg):
                (vraag,) = self._vragen(self._regel("2.00", kg=kg))
                self.assertTrue(vraag.sleutel.startswith("gewicht:"))

    def test_antwoord_geldt_ook_als_een_andere_bon_de_vraag_wegneemt(self) -> None:
        for keuze, incl in (("oud", False), ("btw", True)):
            with self.subTest(keuze=keuze):
                naam = f"Bloem {keuze}"
                self.ingredient = Ingredient.objects.create(tenant=self.tenant, name=naam)
                self._accepteer(self._regel("10.00", ingredient=self.ingredient))
                regel = self._regel("12.10", ingredient=self.ingredient)
                (vraag,) = self._vragen(regel)
                self._accepteer(self._regel("11.40", ingredient=self.ingredient))
                self._accepteer(self._regel("12.12", ingredient=self.ingredient), "klopt")
                self.assertEqual(self._vragen(regel), [])
                bevestig_levering(
                    regel.levering, actor=self.user, antwoorden={vraag.sleutel: keuze}
                )
                self.assertEqual(self._prijs(), Decimal("12.12"))
                regel.refresh_from_db()
                self.assertEqual(regel.prijs_incl_btw, incl)

    def test_prijs_van_voor_het_spoor_hoort_bij_wat_normaal_is(self) -> None:
        Ingredient.objects.filter(pk=self.ingredient.pk).update(
            cost_per_kg=Decimal("2.30"), created_at="2026-05-01T10:00:00Z"
        )
        self.ingredient.refresh_from_db()
        self._accepteer(self._regel("2.85", supplier=self.molen_b))
        self.assertEqual(self._vragen(self._regel("2.30")), [])

    def test_wachtrij_kost_niet_meer_queries_bij_meer_vragen(self) -> None:
        aantallen = []
        regel: Leveringsregel | None = None
        for nummer in range(3):
            ingredient = Ingredient.objects.create(tenant=self.tenant, name=f"Meel {nummer}")
            self._accepteer(self._regel("2.00", ingredient=ingredient))
            levering: Levering | None = regel.levering if regel else None
            regel = self._regel("6.00", ingredient=ingredient)
            if levering is not None:
                regel.levering = levering
                regel.save(update_fields=["levering"])
            Levering.objects.filter(status="concept", regels=None).delete()
            with CaptureQueriesContext(connection) as ctx:
                regels = list(regel.levering.regels.select_related("ingredient"))
                self.assertEqual(len(vragen_bij_levering(regel.levering, regels)), nummer + 1)
            aantallen.append(len(ctx))
        self.assertEqual(aantallen[0], aantallen[-1])

    def test_antwoord_vervalt_als_de_prijs_wijzigt(self) -> None:
        self._accepteer(self._regel("2.00"))
        regel = self._regel("6.00")
        antwoorden = {v.sleutel: "klopt" for v in self._vragen(regel)}
        Leveringsregel.objects.filter(pk=regel.pk).update(inkoopprijs=Decimal("60.00"))
        with self.assertRaises(BevestigFout):
            bevestig_levering(regel.levering, actor=self.user, antwoorden=antwoorden)

    def test_een_ander_ingredient_heeft_een_eigen_geheugen(self) -> None:
        self._accepteer(self._regel("2.00"))
        ander = Ingredient.objects.create(tenant=self.tenant, name="Testzout")
        self.assertEqual(self._vragen(self._regel("60.00", kg="1", ingredient=ander)), [])

    # --- factuur ---

    def _factuur(self, prijs: str, totaal: str | None, **velden: object) -> Inkoopfactuur:
        self._accepteer(self._regel("2.00"))
        regel = Leveringsregel.objects.get()
        factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant,
            supplier=self.molen,
            factuurdatum=DAG,
            totaal=Decimal(totaal) if totaal else None,
            totaal_incl_btw=bool(velden.pop("incl", False)),
        )
        InkoopfactuurRegel.objects.create(
            factuur=factuur,
            leveringsregel=regel,
            ruwe_naam="Bloem",
            hoeveelheid=Decimal("100"),
            eenheid="kg",
            prijs=Decimal(prijs),
            prijs_soort="per_kg",
        )
        return factuur

    def test_ronde_factuur_met_normale_prijs_loopt_door(self) -> None:
        for totaal, incl in (("210.00", False), ("228.90", True)):
            with self.subTest(totaal=totaal):
                Inkoopfactuur.objects.all().delete()
                Leveringsregel.objects.all().delete()
                neem_prijzen_over(self._factuur("2.10", totaal, incl=incl), actor=self.user)
                self.assertEqual(self._prijs(), Decimal("2.10"))

    def test_factuur_die_niet_optelt_vraagt_en_draait_alles_terug(self) -> None:
        factuur = self._factuur("2.10", "999.00")
        self.assertFalse(factuur_rekent_rond(factuur))
        with self.assertRaises(PrijsVragen):
            neem_prijzen_over(factuur, actor=self.user)
        self.assertEqual(Leveringsregel.objects.get().inkoopprijs, Decimal("2.00"))
        self.assertEqual(self._prijs(), Decimal("2.00"))

    def test_factuurscherm_toont_de_vraag_en_neemt_het_antwoord_aan(self) -> None:
        factuur = self._factuur("0.34", "34.00")
        client = Client()
        client.force_login(self.user)
        url = reverse("sourcing:factuur_prijzen_overnemen", args=[factuur.pk])
        scherm = client.post(url)
        self.assertContains(scherm, "83% goedkoper")
        sleutel = scherm.context["vragen"][0]["vraag"].sleutel
        self.assertEqual(client.post(url, {f"vraag:{sleutel}": "oud"}).status_code, 302)
        self.assertEqual(self._prijs(), Decimal("2.00"))

    # --- wachtrij ---

    def test_wachtrij_toont_de_vraag_en_bevestigen_vraagt_het_antwoord(self) -> None:
        self._accepteer(self._regel("2.00"))
        regel = self._regel("6.00")
        client = Client()
        client.force_login(self.user)
        (lev,) = client.get(reverse("sourcing:pakbon_wachtrij")).json()["leveringen"]
        (vraag,) = lev["vragen"]
        self.assertEqual(vraag["regel_id"], regel.pk)

        geweigerd = client.post(lev["bevestig_url"])
        self.assertEqual(geweigerd.status_code, 409)
        self.assertEqual(geweigerd.json()["vragen"], [vraag])
        self.assertEqual(client.post(lev["bevestig_url"], {"antwoorden": "[1]"}).status_code, 400)
        antwoorden = json.dumps({vraag["sleutel"]: "klopt"})
        self.assertEqual(
            client.post(lev["bevestig_url"], {"antwoorden": antwoorden}).status_code, 200
        )
        self.assertEqual(self._prijs(), Decimal("6.00"))
