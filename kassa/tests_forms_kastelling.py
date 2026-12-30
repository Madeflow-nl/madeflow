"""Tests voor `KastellingForm`: de buitendeur van de kassatelling."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.forms_kastelling import KastellingForm, KastellingLijstForm
from kassa.models import COUPURE_SLEUTELS


def _post(**overrides: Any) -> dict[str, Any]:
    """Een geldige post: drie briefjes van 50, twee van 20, een munt van 2 euro."""
    data: dict[str, Any] = {
        "coupure_5000": "3",
        "coupure_2000": "2",
        "coupure_200": "1",
        "bankafdracht": "100,00",
        "reden": "",
    }
    data.update(overrides)
    return data


class KastellingFormTests(MadeFlowTestCase):
    def test_geldige_telling_wordt_geaccepteerd(self) -> None:
        form = KastellingForm(_post(), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.totaal_geteld(), Decimal("192.00"))
        self.assertEqual(form.cleaned_bankafdracht(), Decimal("100.00"))

    def test_alle_vijftien_coupures_krijgen_een_veld(self) -> None:
        form = KastellingForm(tenant=self.tenant)

        for sleutel in COUPURE_SLEUTELS:
            self.assertIn(f"coupure_{sleutel}", form.fields)
        self.assertEqual(len(form.rijen()), 15)

    def test_kommagetal_als_aantal_wordt_geweigerd_met_een_nette_fout(self) -> None:
        form = KastellingForm(_post(coupure_5000="2.5"), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["coupure_5000"], ["Vul een heel getal in."])

    def test_negatief_aantal_wordt_geweigerd(self) -> None:
        form = KastellingForm(_post(coupure_5000="-1"), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["coupure_5000"], ["Kan niet negatief zijn."])

    def test_leeg_coupure_veld_telt_als_nul(self) -> None:
        form = KastellingForm(_post(coupure_5000="", bankafdracht="40,00"), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_coupures()["5000"], 0)
        self.assertEqual(form.totaal_geteld(), Decimal("42.00"))

    def test_bankafdracht_hoger_dan_het_getelde_totaal_wordt_geweigerd(self) -> None:
        form = KastellingForm(_post(bankafdracht="500,00"), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertEqual(
            form.errors["bankafdracht"],
            ["Je kunt niet meer naar de bank brengen dan er geteld in de kassalade ligt."],
        )

    def test_bankafdracht_gelijk_aan_het_getelde_totaal_mag(self) -> None:
        form = KastellingForm(_post(bankafdracht="192,00"), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_negatieve_bankafdracht_wordt_geweigerd(self) -> None:
        form = KastellingForm(_post(bankafdracht="-1,00"), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["bankafdracht"], ["Kan niet negatief zijn."])

    def test_lege_bankafdracht_is_nul_euro(self) -> None:
        form = KastellingForm(_post(bankafdracht=""), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_bankafdracht(), Decimal("0.00"))

    def test_lege_reden_is_geldig_op_formulierniveau(self) -> None:
        """De meldgrens-regel hangt van het systeembedrag af en zit in de service."""
        form = KastellingForm(_post(reden=""), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_eerste_telling_eist_een_startbedrag(self) -> None:
        form = KastellingForm(_post(), tenant=self.tenant, is_eerste_telling=True)

        self.assertFalse(form.is_valid())
        self.assertIn("startbedrag", form.errors)

    def test_eerste_telling_accepteert_het_startbedrag_met_een_komma(self) -> None:
        form = KastellingForm(
            _post(startbedrag="134,80", begindatum="2026-09-07", begintijd="18:28"),
            tenant=self.tenant,
            is_eerste_telling=True,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["startbedrag"], Decimal("134.80"))

    def test_zonder_eerste_telling_bestaat_het_startbedrag_veld_niet(self) -> None:
        """Een meegepost startbedrag wordt genegeerd; het komt dan uit de ketting."""
        form = KastellingForm(_post(startbedrag="999,00"), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn("startbedrag", form.fields)
        self.assertNotIn("startbedrag", form.cleaned_data)

    def test_negatief_startbedrag_wordt_geweigerd(self) -> None:
        form = KastellingForm(
            _post(startbedrag="-5,00", begindatum="2026-09-07", begintijd="18:28"),
            tenant=self.tenant,
            is_eerste_telling=True,
        )

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["startbedrag"], ["Kan niet negatief zijn."])

    def test_het_ketting_vertrekpunt_reist_verborgen_mee(self) -> None:
        form = KastellingForm(_post(vorige_telling_id="42"), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["vorige_telling_id"], 42)

    def test_zonder_vertrekpunt_is_het_de_eerste_telling(self) -> None:
        form = KastellingForm(_post(), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["vorige_telling_id"])

    def test_eerste_telling_eist_een_beginmoment(self) -> None:
        form = KastellingForm(
            _post(startbedrag="155,70"), tenant=self.tenant, is_eerste_telling=True
        )

        self.assertFalse(form.is_valid())
        self.assertIn("begindatum", form.errors)
        self.assertIn("begintijd", form.errors)

    def test_beginmoment_wordt_in_de_tijdzone_van_de_bakkerij_samengesteld(self) -> None:
        form = KastellingForm(
            _post(startbedrag="155,70", begindatum="2026-09-07", begintijd="18:28"),
            tenant=self.tenant,
            is_eerste_telling=True,
        )

        self.assertTrue(form.is_valid(), form.errors)
        moment = form.cleaned_beginmoment()
        assert moment is not None
        self.assertEqual(timezone.localtime(moment).strftime("%Y-%m-%d %H:%M"), "2026-09-07 18:28")

    def test_beginmoment_in_de_toekomst_wordt_geweigerd(self) -> None:
        morgen = (timezone.localdate() + timedelta(days=1)).isoformat()
        form = KastellingForm(
            _post(startbedrag="155,70", begindatum=morgen, begintijd="09:00"),
            tenant=self.tenant,
            is_eerste_telling=True,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("toekomst", form.errors["begindatum"][0])

    def test_zonder_eerste_telling_bestaan_de_beginmoment_velden_niet(self) -> None:
        form = KastellingForm(_post(begindatum="2026-09-07", begintijd="18:28"), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn("begindatum", form.fields)
        self.assertIsNone(form.cleaned_beginmoment())


class KastellingLijstFormTests(MadeFlowTestCase):
    def test_geldig_paginanummer_komt_er_uit(self) -> None:
        self.assertEqual(KastellingLijstForm({"page": "3"}).page_number, 3)

    def test_geen_paginanummer_is_pagina_een(self) -> None:
        self.assertEqual(KastellingLijstForm({}).page_number, 1)

    def test_onzin_valt_terug_op_pagina_een(self) -> None:
        self.assertEqual(KastellingLijstForm({"page": "nul"}).page_number, 1)
        self.assertEqual(KastellingLijstForm({"page": "-4"}).page_number, 1)


class KasladeKeuzeFormTests(MadeFlowTestCase):
    """PLAN_KASLADES: alleen een actieve la van de eigen bakkerij telt als keuze."""

    def test_eigen_actieve_la_en_niets_anders(self) -> None:
        from kassa.forms_kastelling import KasladeKeuzeForm
        from kassa.models_kaslade import Kaslade

        eigen = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        uit = Kaslade.objects.create(tenant=self.tenant, naam="Oud", actief=False)
        self.assertEqual(KasladeKeuzeForm({"la": eigen.pk}, tenant=self.tenant).gekozen(), eigen)
        self.assertIsNone(KasladeKeuzeForm({"la": uit.pk}, tenant=self.tenant).gekozen())
        self.assertIsNone(KasladeKeuzeForm({"la": "x"}, tenant=self.tenant).gekozen())
        self.assertIsNone(KasladeKeuzeForm({}, tenant=self.tenant).gekozen())
