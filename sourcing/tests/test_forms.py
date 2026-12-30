"""Tests voor de sourcing-forms (de buitendeuren): massabalans-periode + trace-keuze.

Bevroren "vandaag" = 2026-05-06 (FrozenTimeMixin); de presets rekenen daar vanaf,
dus de verwachte periodes zijn deterministisch.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe
from sourcing.forms import (
    FactuurLeverancierForm,
    FactuurPrijzenForm,
    FactuurregelLeveringForm,
    LeveringBevestigForm,
    MassabalansPeriodeForm,
    TraceTerugForm,
    TraceVooruitForm,
)
from sourcing.models import Levering, LeveringStatus, Supplier


class MassabalansPeriodeFormTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_default_is_huidige_maand(self) -> None:
        # Lege GET -> default = de maand rond de bevroren datum (mei 2026).
        form = MassabalansPeriodeForm({})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["preset"], MassabalansPeriodeForm.HUIDIGE_MAAND)
        self.assertEqual(form.cleaned_data["start"], date(2026, 5, 1))
        self.assertEqual(form.cleaned_data["end"], date(2026, 5, 31))

    def test_vorige_maand(self) -> None:
        form = MassabalansPeriodeForm({"preset": MassabalansPeriodeForm.VORIGE_MAAND})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["start"], date(2026, 4, 1))
        self.assertEqual(form.cleaned_data["end"], date(2026, 4, 30))

    def test_kwartaal(self) -> None:
        # 6 mei valt in Q2 -> april t/m juni.
        form = MassabalansPeriodeForm({"preset": MassabalansPeriodeForm.KWARTAAL})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["start"], date(2026, 4, 1))
        self.assertEqual(form.cleaned_data["end"], date(2026, 6, 30))

    def test_aangepast_bereik_overstemt_preset(self) -> None:
        form = MassabalansPeriodeForm(
            {
                "preset": MassabalansPeriodeForm.HUIDIGE_MAAND,
                "van": "2026-03-10",
                "tot": "2026-03-20",
            }
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["preset"], MassabalansPeriodeForm.AANGEPAST)
        self.assertEqual(form.cleaned_data["start"], date(2026, 3, 10))
        self.assertEqual(form.cleaned_data["end"], date(2026, 3, 20))

    def test_van_na_tot_is_ongeldig(self) -> None:
        form = MassabalansPeriodeForm({"van": "2026-03-20", "tot": "2026-03-10"})

        self.assertFalse(form.is_valid())
        self.assertIn("tot", form.errors)

    def test_onleesbare_datum_is_ongeldig(self) -> None:
        form = MassabalansPeriodeForm({"van": "geen-datum", "tot": "2026-03-10"})

        self.assertFalse(form.is_valid())

    def test_default_range_is_huidige_maand(self) -> None:
        self.assertEqual(
            MassabalansPeriodeForm.default_range(), (date(2026, 5, 1), date(2026, 5, 31))
        )


class TraceFormTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Trace-recept", final_weight=Decimal("1000")
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Trace-brood",
            sku="TRC",
            is_active=True,
            weight_grams=1000,
            recipe=self.recipe,
            vat_category=self.vat_laag,
        )
        supplier = Supplier.objects.create(tenant=self.tenant, name="Trace-leverancier")
        self.levering = Levering.objects.create(
            tenant=self.tenant, supplier=supplier, status=LeveringStatus.BEVESTIGD
        )

    def test_terug_form_geldig(self) -> None:
        form = TraceTerugForm(
            {"product": self.product.id, "bakdag": "2026-05-14"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_terug_form_vereist_product_en_bakdag(self) -> None:
        self.assertFalse(TraceTerugForm({}, tenant=self.tenant).is_valid())

    def test_terug_form_scope_alleen_producten_met_recept(self) -> None:
        zonder_recept = Product.objects.create(
            tenant=self.tenant, name="Geen recept", sku="NOREC", is_active=True
        )
        form = TraceTerugForm(
            {"product": zonder_recept.id, "bakdag": "2026-05-14"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())  # buiten de queryset (recipe__isnull)

    def test_vooruit_form_geldig_met_bevestigde_levering(self) -> None:
        form = TraceVooruitForm({"levering": self.levering.id}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_vooruit_form_weigert_concept_levering(self) -> None:
        concept = Levering.objects.create(tenant=self.tenant, status=LeveringStatus.CONCEPT)
        form = TraceVooruitForm({"levering": concept.id}, tenant=self.tenant)
        self.assertFalse(form.is_valid())  # alleen BEVESTIGD in de queryset


class FactuurregelLeveringFormTests(MadeFlowTestCase):
    """De buitendeur van de inhaalslag: welk ingredient is deze factuurregel?"""

    def setUp(self) -> None:
        super().setUp()
        self.sesam = Ingredient.objects.create(tenant=self.tenant, name="Sesamzaad")

    def test_eigen_ingredient_is_geldig(self) -> None:
        form = FactuurregelLeveringForm({"ingredient": self.sesam.pk}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_zonder_ingredient_is_ongeldig(self) -> None:
        form = FactuurregelLeveringForm({}, tenant=self.tenant)

        self.assertFalse(form.is_valid())

    def test_gearchiveerd_ingredient_staat_niet_in_de_keuze(self) -> None:
        self.sesam.is_active = False
        self.sesam.save(update_fields=["is_active"])

        form = FactuurregelLeveringForm({"ingredient": self.sesam.pk}, tenant=self.tenant)

        self.assertFalse(form.is_valid())

    def test_ingredient_van_een_andere_tenant_valt_buiten_de_keuze(self) -> None:
        from core.models import Tenant

        andere = Tenant.objects.create(name="Andere bakker", slug="andere-form")
        vreemd = Ingredient.objects.create(tenant=andere, name="Vreemd zaad")

        form = FactuurregelLeveringForm({"ingredient": vreemd.pk}, tenant=self.tenant)

        self.assertFalse(form.is_valid())


class FactuurLeverancierFormTests(MadeFlowTestCase):
    """De leverancier-correctie op een factuur: alleen eigen, actieve leveranciers."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

    def test_eigen_leverancier_is_geldig(self) -> None:
        form = FactuurLeverancierForm({"supplier": self.supplier.pk}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_zonder_keuze_is_ongeldig(self) -> None:
        form = FactuurLeverancierForm({}, tenant=self.tenant)

        self.assertFalse(form.is_valid())

    def test_leverancier_van_andere_tenant_valt_buiten_de_keuze(self) -> None:
        from core.models import Tenant

        andere = Tenant.objects.create(name="Andere bakker", slug="andere-lev-form")
        vreemd = Supplier.objects.create(tenant=andere, name="Vreemde molen")

        form = FactuurLeverancierForm({"supplier": vreemd.pk}, tenant=self.tenant)

        self.assertFalse(form.is_valid())


class LeveringBevestigFormTests(MadeFlowTestCase):
    def test_leeg_is_gewone_bevestiging(self) -> None:
        form = LeveringBevestigForm({})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["toch"])

    def test_toch_met_reden_is_geldig(self) -> None:
        form = LeveringBevestigForm({"toch": "true", "reden": "Dozen nagewogen, klopt."})

        self.assertTrue(form.is_valid(), form.errors)

    def test_toch_zonder_reden_is_ongeldig(self) -> None:
        form = LeveringBevestigForm({"toch": "true", "reden": "   kort   "})

        self.assertFalse(form.is_valid())


class AntwoordenFormTests(SimpleTestCase):
    def test_factuur_prijzen_form_leest_alleen_de_vragen(self) -> None:
        form = FactuurPrijzenForm({"vraag:prijs:1:2.00": "oud", "iets": "anders"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["antwoorden"], {"prijs:1:2.00": "oud"})

    def test_levering_bevestig_form_weigert_een_rare_vorm(self) -> None:
        self.assertTrue(LeveringBevestigForm({}).is_valid())
        self.assertTrue(LeveringBevestigForm({"antwoorden": '{"a": "klopt"}'}).is_valid())
        for antwoorden in ('{"a": 1}', "[1]", "geen json"):
            with self.subTest(antwoorden=antwoorden):
                self.assertFalse(LeveringBevestigForm({"antwoorden": antwoorden}).is_valid())
