"""Tests voor de receptinhoud: vaste vorm, alleen bij een recept, vullen uit de bladen."""

from __future__ import annotations

import copy
import json
import tempfile
from io import StringIO
from pathlib import Path
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Product
from products.services.receptinhoud import valideer_receptinhoud, zet_receptinhoud

INHOUD: dict[str, Any] = {
    "versie": 1,
    "ondertitel": "Zelfgemaakt voorbeeld voor de importtests.",
    "kenmerken": [{"waarde": "3", "eenheid": "", "label": "broden", "toelichting": ""}],
    "secties": [
        {
            "kop": "Dag 1",
            "titel": "De desem",
            "intro": "",
            "stappen": [
                {
                    "tijd": "07:00",
                    "titel": "Desem verversen",
                    "ingredienten": [{"hoeveelheid": "50 g", "naam": "water"}],
                    "tekst": "Meng goed.",
                    "tips": [{"kop": "Waarom?", "tekst": "Daarom."}],
                },
                {"tijd": "", "titel": "30 min", "ingredienten": [], "tekst": "", "rust": True},
            ],
        }
    ],
}


class ValideerReceptinhoudTests(TwoTenantTestCase):
    def test_geldige_en_lege_inhoud(self) -> None:
        self.assertEqual(valideer_receptinhoud(INHOUD), INHOUD)
        extra = {
            **INHOUD,
            "duur": "in twee dagen",
            "categorie": "Brood",
            "tijden": {"bakken": "PT40M", "totaal": "P1DT8H"},
            "gereedschap": ["thermometer"],
            "trefwoorden": ["masteluin"],
        }
        self.assertEqual(valideer_receptinhoud(extra), extra)
        self.assertEqual(valideer_receptinhoud({}), {})

    def test_verkeerde_vorm_geweigerd(self) -> None:
        def met(pad: list[Any], waarde: Any) -> dict[str, Any]:
            data = copy.deepcopy(INHOUD)
            plek: Any = data
            for stap in pad[:-1]:
                plek = plek[stap]
            plek[pad[-1]] = waarde
            return data

        fout = [
            met(["versie"], 2),
            met(["secties"], []),
            met(["extra"], "x"),
            met(["secties", 0, "stappen", 0, "tekst"], 5),
            met(["secties", 0, "stappen", 0, "tekst"], "x" * 2001),
            met(["secties", 0, "stappen", 0, "ingredienten"], "50 g water"),
            met(["secties", 0, "stappen", 1, "rust"], "ja"),
            met(["tijden"], {"bakken": "40 minuten"}),
            met(["tijden"], {"koelen": "PT1H"}),
            met(["trefwoorden"], "masteluin"),
            met(["gereedschap"], [5]),
            ["geen object"],
        ]
        for data in fout:
            with self.subTest(data=str(data)[:60]), self.assertRaises(ValidationError):
                valideer_receptinhoud(data)


class ZetReceptinhoudTests(TwoTenantTestCase):
    def test_alleen_een_recept(self) -> None:
        recept = Product.objects.create(tenant=self.tenant, name="Masteluin", is_digitaal=True)
        zet_receptinhoud(recept, INHOUD)
        recept.refresh_from_db()
        self.assertEqual(recept.recept_inhoud["ondertitel"], INHOUD["ondertitel"])
        meel = Product.objects.create(tenant=self.tenant, name="Lennox")
        with self.assertRaises(ValidationError):
            zet_receptinhoud(meel, INHOUD)


class VulReceptinhoudTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True
        )
        self.map = tempfile.TemporaryDirectory()
        self.bestand = Path(self.map.name) / "inhoud.json"

    def tearDown(self) -> None:
        self.map.cleanup()
        super().tearDown()

    def _schrijf(self, recepten: dict[str, object]) -> None:
        self.bestand.write_text(json.dumps({"recepten": recepten}), encoding="utf-8")

    def _run(self, *args: str, tenant: str = "") -> str:
        uit = StringIO()
        call_command(
            "vul_receptinhoud",
            "--tenant",
            tenant or self.tenant.slug,
            "--bestand",
            str(self.bestand),
            *args,
            stdout=uit,
        )
        return uit.getvalue()

    def test_voorstel_schrijft_niets_apply_wel(self) -> None:
        self._schrijf({str(self.recept.pk): {"naam": "Masteluin", "recept": INHOUD}})
        self.assertIn("VOORSTEL", self._run())
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.recept_inhoud, {})
        self._run("--apply")
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.recept_inhoud, INHOUD)
        self.assertTrue(ActivityLog.objects.filter(action="receptinhoud_ingelezen").exists())
        self.assertIn("(gelijk)", self._run())

    def test_verkeerde_vorm_stopt_alles(self) -> None:
        tweede = Product.objects.create(tenant=self.tenant, name="Tweede", is_digitaal=True)
        self._schrijf(
            {
                str(tweede.pk): {"naam": "Tweede", "recept": INHOUD},
                str(self.recept.pk): {"naam": "Masteluin", "recept": {"versie": 9}},
            }
        )
        with self.assertRaises(CommandError):
            self._run("--apply")
        tweede.refresh_from_db()
        self.assertEqual(tweede.recept_inhoud, {})

    def test_recept_van_andere_tenant_stopt(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim", is_digitaal=True)
        self._schrijf({str(vreemd.pk): {"naam": "Geheim", "recept": INHOUD}})
        with self.assertRaises(CommandError):
            self._run("--apply")
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.recept_inhoud, {})
