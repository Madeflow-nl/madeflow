"""Dedicated form tests voor kassa-forms (ADR-0002 form-test-regel)."""

from __future__ import annotations

from datetime import date, timedelta

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from kassa.services.dagafsluiten import DagafsluitRegel
from products.models import Product

from .forms import (
    DAGAFSLUIT_TERUGBLIK_DAGEN,
    DagafsluitDatumForm,
    DagafsluitenForm,
    ReceiptEmailForm,
)


class ReceiptEmailFormTests(MadeFlowTestCase):
    def test_valid_email(self) -> None:
        form = ReceiptEmailForm({"email": "klant@example.com"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["email"], "klant@example.com")

    def test_invalid_email(self) -> None:
        form = ReceiptEmailForm({"email": "geen-adres"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Vul een geldig e-mailadres in", str(form.errors["email"]))

    def test_missing_email(self) -> None:
        form = ReceiptEmailForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)


class DagafsluitenFormTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)
        self.regels = [DagafsluitRegel(product=self.brood, aantal_over=0)]

    def test_dynamisch_veld_per_product(self) -> None:
        form = DagafsluitenForm(regels=self.regels)
        self.assertIn(f"over_{self.brood.pk}", form.fields)

    def test_cleaned_overs_leest_waarde(self) -> None:
        form = DagafsluitenForm({f"over_{self.brood.pk}": "6"}, regels=self.regels)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_overs(), {self.brood.pk: 6})

    def test_leeg_veld_wordt_nul(self) -> None:
        form = DagafsluitenForm({}, regels=self.regels)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_overs(), {self.brood.pk: 0})

    def test_negatief_geweigerd(self) -> None:
        form = DagafsluitenForm({f"over_{self.brood.pk}": "-1"}, regels=self.regels)
        self.assertFalse(form.is_valid())
        self.assertIn(f"over_{self.brood.pk}", form.errors)

    def test_uitschieter_default_uit(self) -> None:
        form = DagafsluitenForm({}, regels=self.regels)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["is_uitschieter"])

    def test_uitschieter_aangevinkt(self) -> None:
        form = DagafsluitenForm({"is_uitschieter": "on"}, regels=self.regels)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["is_uitschieter"])


class DagafsluitDatumFormTests(FrozenTimeMixin, MadeFlowTestCase):
    """De dag-keuze: leeg = vandaag, tot 7 dagen terug mag, toekomst en ouder niet."""

    # FrozenTimeMixin: today = woensdag 6 mei 2026.
    TODAY = date(2026, 5, 6)

    def test_leeg_veld_wordt_vandaag(self) -> None:
        form = DagafsluitDatumForm({})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["datum"], self.TODAY)

    def test_gisteren_mag(self) -> None:
        gisteren = self.TODAY - timedelta(days=1)
        form = DagafsluitDatumForm({"datum": gisteren.isoformat()})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["datum"], gisteren)

    def test_oudste_dag_binnen_venster_mag(self) -> None:
        oudste = self.TODAY - timedelta(days=DAGAFSLUIT_TERUGBLIK_DAGEN)
        form = DagafsluitDatumForm({"datum": oudste.isoformat()})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["datum"], oudste)

    def test_te_ver_terug_geweigerd(self) -> None:
        te_oud = self.TODAY - timedelta(days=DAGAFSLUIT_TERUGBLIK_DAGEN + 1)
        form = DagafsluitDatumForm({"datum": te_oud.isoformat()})
        self.assertFalse(form.is_valid())
        self.assertIn("dagen terug", str(form.errors["datum"]))

    def test_toekomst_geweigerd(self) -> None:
        form = DagafsluitDatumForm({"datum": (self.TODAY + timedelta(days=1)).isoformat()})
        self.assertFalse(form.is_valid())
        self.assertIn("toekomst", str(form.errors["datum"]))

    def test_onzin_datum_geweigerd(self) -> None:
        form = DagafsluitDatumForm({"datum": "gisteren"})
        self.assertFalse(form.is_valid())
        self.assertIn("Ongeldige datum", str(form.errors["datum"]))


class DagrapportFormTests(MadeFlowTestCase):
    """Welke kassadag het dagrapport toont (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT)."""

    def test_leeg_en_geldige_dag(self) -> None:
        from .forms import DagrapportForm

        leeg = DagrapportForm({})
        self.assertTrue(leeg.is_valid())
        self.assertIsNone(leeg.cleaned_data["dag"])
        form = DagrapportForm({"dag": "2026-08-15"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["dag"], date(2026, 8, 15))
        self.assertFalse(DagrapportForm({"dag": "gisteren"}).is_valid())
