"""Tests voor in gebruik nemen (ADR-0023, COMMIT_B5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from recipes.models import Ingredient, RecipeIngredient
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.calc.stand import NietEenduidig
from recipes.services.recept_in_gebruik import NAAM_BUITEN_HET_SCHERM, gevolgen_van, neem_in_gebruik
from recipes.services.recept_proef import maak_proef, versie_in_gebruik
from recipes.services.recept_versie import bouw_snapshot
from recipes.tests.test_services_recept_versie import VersieBasis
from recipes.tests.test_services_recept_versie_dag import _schrijvend


class InGebruikTests(FrozenTimeMixin, VersieBasis):
    def _proef_met_water(self, pct: str) -> RecipeVersion:
        proef = maak_proef(self.brood, "meer water")
        snapshot = proef.snapshot
        for regel in snapshot["regels"]:
            if regel["naam"] == "V-water":
                regel["percentage"] = pct
        proef.snapshot = snapshot
        proef.save()
        return proef

    def _water(self) -> Decimal | None:
        return RecipeIngredient.objects.get(recipe=self.brood, ingredient=self.water).percentage

    def test_direct_in_gebruik_schrijft_live_en_sluit_de_vorige_af(self) -> None:
        v1 = versie_in_gebruik(self.brood)
        proef = self._proef_met_water("72")

        neem_in_gebruik(proef)

        self.assertEqual(self._water(), Decimal("72"))
        proef.refresh_from_db()
        v1.refresh_from_db()
        self.assertEqual(
            (proef.status, v1.status), (RecipeVersionStatus.IN_GEBRUIK, RecipeVersionStatus.EERDER)
        )
        self.assertIsNotNone(v1.in_gebruik_tot)
        self.assertEqual(proef.snapshot, bouw_snapshot(self.brood))

    def test_ingangsdatum_later_plant_en_laat_live_met_rust(self) -> None:
        proef = self._proef_met_water("72")
        morgen = timezone.localdate() + timedelta(days=1)

        neem_in_gebruik(proef, morgen)

        self.assertEqual(self._water(), Decimal("70"))
        proef.refresh_from_db()
        self.assertEqual((proef.status, proef.ingangsdatum), (RecipeVersionStatus.GEPLAND, morgen))

    def test_nieuwe_planning_zet_de_vorige_terug_op_proef(self) -> None:
        morgen = timezone.localdate() + timedelta(days=1)
        a = self._proef_met_water("72")
        neem_in_gebruik(a, morgen)
        b = self._proef_met_water("74")
        neem_in_gebruik(b, morgen + timedelta(days=1))
        a.refresh_from_db()
        self.assertEqual((a.status, a.ingangsdatum), (RecipeVersionStatus.PROEF, None))

    def test_datum_in_het_verleden_en_eerdere_versie_weigeren(self) -> None:
        proef = self._proef_met_water("72")
        with self.assertRaises(ValidationError):
            neem_in_gebruik(proef, timezone.localdate() - timedelta(days=1))
        with self.assertRaises(ValidationError):
            neem_in_gebruik(versie_in_gebruik(self.brood))

    def test_wijziging_buiten_het_scherm_om_wordt_eerst_vastgelegd(self) -> None:
        proef = self._proef_met_water("72")
        RecipeIngredient.objects.filter(recipe=self.brood, ingredient=self.water).update(
            percentage=Decimal("71")
        )

        neem_in_gebruik(proef)

        buiten = RecipeVersion.objects.get(recipe=self.brood, naam=NAAM_BUITEN_HET_SCHERM)
        self.assertEqual(buiten.status, RecipeVersionStatus.EERDER)
        water = [r for r in buiten.snapshot["regels"] if r["naam"] == "V-water"][0]
        self.assertEqual(water["percentage"], "71.00")

    def test_mislukt_herstel_laat_alles_zoals_het_was(self) -> None:
        proef = self._proef_met_water("72")
        with mock.patch(
            "recipes.services.recept_in_gebruik.herstel_met_kinderen",
            side_effect=ValidationError("stuk"),
        ):
            with self.assertRaises(ValidationError):
                neem_in_gebruik(proef)
        proef.refresh_from_db()
        self.assertEqual((proef.status, self._water()), (RecipeVersionStatus.PROEF, Decimal("70")))
        self.assertEqual(versie_in_gebruik(self.brood).nummer, 1)

    def test_gevolgen_rekenen_zonder_schrijven_en_zoals_de_oude_weg(self) -> None:
        """R14c: de proef als stand in het geheugen; zelfde uitkomst als herstellen en
        terugdraaien (de terugval bij een deeg dat niet eenduidig is, tot R7c)."""
        proef = self._proef_met_water("80")
        with CaptureQueriesContext(connection) as queries:
            nieuw = gevolgen_van(proef)
        self.assertEqual(_schrijvend(queries), [])
        with mock.patch(
            "recipes.services.recept_in_gebruik.versiestand_van",
            side_effect=NietEenduidig("niet eenduidig"),
        ):
            oud = gevolgen_van(proef)
        self.assertEqual(nieuw, oud)
        self.assertEqual(self._water(), Decimal("70"))

    def test_query_telling_gevolgen(self) -> None:
        """Baseline vóór R14c: 65 query's; nu 32: één voor de recepten die dit recept gebruiken en
        één voor een geplande versie die terug naar proef gaat (bakkersproef 9 dec 2026;
        ``docs/reference/query-baselines.md``)."""
        proef = self._proef_met_water("80")
        with self.assertNumQueries(32):
            gevolgen_van(proef)

    def test_gevolgen_melden_een_nieuw_allergeen_zonder_iets_te_wijzigen(self) -> None:
        sesam = Ingredient.objects.create(
            tenant=self.tenant, name="V-sesam", category="zaden", allergens=["sesame"]
        )
        proef = maak_proef(self.brood, "met sesam")
        snapshot = proef.snapshot
        snapshot["regels"].append(
            {
                "ingredient_id": sesam.pk,
                "naam": "V-sesam",
                "percentage": "5",
                "amount_grams": "190",
                "input_mode": "gram",
                "is_flour": False,
                "is_weekwater": False,
                "display_order": 2,
            }
        )
        proef.snapshot = snapshot
        proef.save()
        live = bouw_snapshot(self.brood)

        gevolgen = gevolgen_van(proef)

        self.assertEqual(bouw_snapshot(self.brood), live)
        self.assertEqual(
            (gevolgen["allergenen_erbij"], gevolgen["allergenen_eraf"]), (["sesame"], [])
        )
        self.assertTrue(gevolgen["declaratie_anders"])
        self.assertTrue(gevolgen["basis_is_huidig"])
        # R16g: het gevolg noemt de batch, niet het stuksgewicht van het recept.
        self.assertNotIn("stuksgewicht", gevolgen)
        self.assertEqual(set(gevolgen["batch"]), {"oud", "nieuw"})

    def _proef_met_sesam(self) -> RecipeVersion:
        sesam = Ingredient.objects.create(
            tenant=self.tenant, name="V-sesam", category="zaden", allergens=["sesame"]
        )
        proef = maak_proef(self.brood, "met sesam")
        snapshot = proef.snapshot
        snapshot["regels"].append(
            {
                "ingredient_id": sesam.pk,
                "naam": "V-sesam",
                "percentage": "5",
                "amount_grams": "190",
                "input_mode": "gram",
                "is_flour": False,
                "is_weekwater": False,
                "display_order": 2,
            }
        )
        proef.snapshot = snapshot
        proef.save()
        return proef

    def test_declaratie_anders_niet_bij_alleen_eigen_tekst(self) -> None:
        """Oranje 10 dec (f87a5ff34, 3b): heeft elk product van het recept een eigen tekst, dan
        verandert er geen declaratie die de bakker ziet; het venster zegt het dan niet."""
        from products.models import Product

        Product.objects.create(
            tenant=self.tenant,
            name="V eigen",
            recipe=self.brood,
            ingredients_text="Bio bloem, water",
            recipe_ingredients_text="iets anders",
        )

        self.assertFalse(gevolgen_van(self._proef_met_sesam())["declaratie_anders"])

    def test_declaratie_anders_wel_als_een_product_het_recept_volgt(self) -> None:
        from products.models import Product

        Product.objects.create(
            tenant=self.tenant, name="V eigen", recipe=self.brood, ingredients_text="Bio bloem"
        )
        Product.objects.create(tenant=self.tenant, name="V volgt", recipe=self.brood)

        self.assertTrue(gevolgen_van(self._proef_met_sesam())["declaratie_anders"])


class ActiveerGeplandeTests(FrozenTimeMixin, VersieBasis):
    """De dagelijkse activering van geplande versies (COMMIT_B6)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])

    def test_alleen_bereikte_datum_en_schakelaar_aan(self) -> None:
        from django.core.management import call_command

        from recipes.services.recept_in_gebruik import activeer_geplande

        morgen = timezone.localdate() + timedelta(days=1)
        a = maak_proef(self.brood, "morgen")
        neem_in_gebruik(a, morgen)
        b = maak_proef(self.desem, "overmorgen")
        neem_in_gebruik(b, morgen + timedelta(days=1))

        self.assertEqual(activeer_geplande()["in_gebruik"], 0)
        self.assertEqual(
            activeer_geplande(vandaag=morgen), {"in_gebruik": 1, "botsing": [], "mislukt": []}
        )
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(
            (a.status, b.status), (RecipeVersionStatus.IN_GEBRUIK, RecipeVersionStatus.GEPLAND)
        )
        self.assertEqual(activeer_geplande(vandaag=morgen)["in_gebruik"], 0)  # idempotent

        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(activeer_geplande(vandaag=morgen + timedelta(days=1))["in_gebruik"], 0)
        call_command("recept_versies_activeren")

    def test_een_mislukt_recept_blijft_gepland_en_stopt_de_rest_niet(self) -> None:
        from recipes.services.recept_in_gebruik import activeer_geplande

        morgen = timezone.localdate() + timedelta(days=1)
        a = maak_proef(self.brood, "a")
        neem_in_gebruik(a, morgen)
        b = maak_proef(self.desem, "b")
        neem_in_gebruik(b, morgen)
        echt = neem_in_gebruik

        def soms_stuk(versie: RecipeVersion, *args: object, **kw: object) -> RecipeVersion:
            if versie.pk == a.pk:
                raise ValidationError("stuk")
            return echt(versie)

        with mock.patch(
            "recipes.services.recept_in_gebruik.neem_in_gebruik", side_effect=soms_stuk
        ):
            uitkomst = activeer_geplande(vandaag=morgen)

        self.assertEqual((uitkomst["in_gebruik"], [m[0] for m in uitkomst["mislukt"]]), (1, [a.pk]))
        a.refresh_from_db()
        self.assertEqual(a.status, RecipeVersionStatus.GEPLAND)


class GebruikersAllergenenTests(FrozenTimeMixin, VersieBasis):
    """Bakkersproef 9 dec 2026: de basis kreeg notenmix vanaf 11 dec; de variant toonde geen Noten
    en het venster "In gebruik nemen" noemde de variant niet. Etiket en webshop kregen geen
    melding om opnieuw te synchroniseren."""

    def setUp(self) -> None:
        super().setUp()
        from products.models import Product
        from recipes.models import Recipe, RecipeComposition

        self.variant = Recipe.objects.create(tenant=self.tenant, name="V-rozijnenbrood")
        RecipeComposition.objects.create(
            parent_recipe=self.variant,
            child_recipe=self.brood,
            role="voorbereiding",
            amount_grams=Decimal("1000"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="V-rozijnenbrood",
            sku="V-ROZ",
            vat_category=self.vat_laag,
            recipe=self.variant,
            weight_grams=900,
            recipe_synced_at=timezone.now() - timedelta(days=1),
        )
        sesam = Ingredient.objects.create(
            tenant=self.tenant, name="V-sesam", category="zaden", allergens=["sesame"]
        )
        # Een recept dat de variant gebruikt: krijgt de sesam via twee niveaus (koude blik
        # 9453906d4, middel 4: Amandelspijs meldde Speculaas, niet het Sinterklaaszakje).
        self.zakje = Recipe.objects.create(tenant=self.tenant, name="V-zakje")
        RecipeComposition.objects.create(
            parent_recipe=self.zakje,
            child_recipe=self.variant,
            role="voorbereiding",
            amount_grams=Decimal("500"),
        )
        self.zakje_product = Product.objects.create(
            tenant=self.tenant,
            name="V-zakje",
            sku="V-ZAK",
            vat_category=self.vat_laag,
            recipe=self.zakje,
            weight_grams=500,
            recipe_synced_at=timezone.now() - timedelta(days=1),
        )
        self.proef = maak_proef(self.brood, "met sesam")
        snapshot = self.proef.snapshot
        snapshot["regels"].append(
            {
                "ingredient_id": sesam.pk,
                "naam": "V-sesam",
                "percentage": "5",
                "amount_grams": "190",
                "input_mode": "gram",
                "is_flour": False,
                "is_weekwater": False,
                "display_order": 2,
            }
        )
        self.proef.snapshot = snapshot
        self.proef.save()

    def test_het_venster_noemt_de_variant_met_het_nieuwe_allergeen(self) -> None:
        gevolgen = gevolgen_van(self.proef)
        self.assertEqual(
            gevolgen["gebruikers"],
            [
                {
                    "naam": "V-rozijnenbrood",
                    "allergenen_erbij": ["sesame"],
                    "declaratie_anders": True,
                },
                {"naam": "V-zakje", "allergenen_erbij": ["sesame"], "declaratie_anders": True},
            ],
        )

    def test_een_eigen_tekst_bij_de_gebruiker_telt_niet_als_declaratiewijziging(self) -> None:
        """Alleen een product dat de tekst volgt verandert mee; een eigen tekst blijft staan."""
        from products.models import Product

        Product.objects.filter(pk=self.product.pk).update(
            ingredients_text="Mijn eigen tekst", recipe_ingredients_text="Iets anders"
        )
        gevolgen = gevolgen_van(self.proef)
        per_naam = {g["naam"]: g for g in gevolgen["gebruikers"]}
        self.assertFalse(per_naam["V-rozijnenbrood"]["declaratie_anders"])
        self.assertTrue(per_naam["V-zakje"]["declaratie_anders"])

    def test_declaratiewijziging_zonder_nieuw_allergeen_wordt_ook_gemeld(self) -> None:
        """Water wordt melk in Amandelspijs: de etiketten van de gebruikers veranderen stil mee."""
        sesam = Ingredient.objects.get(tenant=self.tenant, name="V-sesam")
        Ingredient.objects.filter(pk=sesam.pk).update(allergens=[])
        gevolgen = gevolgen_van(self.proef)
        self.assertEqual(
            [
                (g["naam"], g["allergenen_erbij"], g["declaratie_anders"])
                for g in gevolgen["gebruikers"]
            ],
            [("V-rozijnenbrood", [], True), ("V-zakje", [], True)],
        )

    def test_in_gebruik_meldt_ook_de_producten_van_de_variant(self) -> None:
        from alerts.models import Alert

        neem_in_gebruik(self.proef)
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant,
                alert_type="recipe_changed",
                related_object_id=self.variant.pk,
            ).exists()
        )

    def test_in_gebruik_meldt_ook_de_producten_twee_niveaus_hoger(self) -> None:
        from alerts.models import Alert

        neem_in_gebruik(self.proef)
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="recipe_changed", related_object_id=self.zakje.pk
            ).exists()
        )

    def test_in_gebruik_zet_het_allergeen_meteen_op_het_product(self) -> None:
        """Besluit productowner 10 dec 2026 ("1a"): zonder synchroniseerknop, ook twee niveaus hoger."""
        neem_in_gebruik(self.proef)
        self.zakje_product.refresh_from_db()
        self.product.refresh_from_db()
        self.assertIn("sesame", self.zakje_product.allergens)
        self.assertIn("sesame", self.product.allergens)

    def test_check_stale_products_sinds(self) -> None:
        """Het product van de variant is na de laatste sync niet verouderd, tenzij sinds."""
        from recipes.services.sync_detection import check_stale_products

        self.variant.refresh_from_db()
        # Het brood en zijn ingrediënten zijn vóór het bevriezen van de tijd gemaakt (echte klok);
        # sinds de subrecepten meetellen (koude blik 9453906d4) moet de sync daarna liggen.
        gesynct = datetime.now(tz=UTC) + timedelta(days=1)
        self.product.recipe_synced_at = gesynct
        self.product.save(update_fields=["recipe_synced_at"])
        self.assertEqual(check_stale_products(self.variant), [])
        later = gesynct + timedelta(minutes=1)
        self.assertEqual(check_stale_products(self.variant, sinds=later), [self.product])

    def test_nachttaak_meldt_ook_de_producten_van_de_variant(self) -> None:
        """Gepland voor morgen: vandaag nog geen melding (er verandert niets), op de ingangsdag
        maakt de nachttaak hem wel (hertest bakkersproef 9 dec 2026)."""
        from alerts.models import Alert
        from recipes.services.recept_in_gebruik import activeer_geplande

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        morgen = timezone.localdate() + timedelta(days=1)
        neem_in_gebruik(self.proef, morgen)
        melding = Alert.objects.filter(
            tenant=self.tenant, alert_type="recipe_changed", related_object_id=self.variant.pk
        )
        self.assertFalse(melding.exists())
        uitkomst = activeer_geplande(vandaag=morgen)
        self.assertEqual(uitkomst["in_gebruik"], 1, uitkomst)
        self.assertTrue(melding.exists())

    def test_venster_noemt_de_geplande_versie_die_terug_naar_proef_gaat(self) -> None:
        morgen = timezone.localdate() + timedelta(days=1)
        neem_in_gebruik(self.proef, morgen)
        self.proef.refresh_from_db()
        nieuw = maak_proef(self.brood, "nog meer")
        gevolgen = gevolgen_van(nieuw)
        self.assertEqual(
            gevolgen["terug_naar_proef"],
            [
                {
                    "nummer": self.proef.nummer,
                    "naam": "met sesam",
                    "ingangsdatum": morgen.isoformat(),
                }
            ],
        )
        self.assertEqual(gevolgen_van(self.proef)["terug_naar_proef"], [])
