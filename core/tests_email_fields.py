"""Tests voor de strikte e-mailvelden en de architectuurregel die ze afdwingt.

Aanleiding (21 okt 2026): een klant tikte ``outlook.comļ``. De browser maakte er
``outlook.xn--com-uva`` van, Django keurde dat goed en de orderbevestiging
strandde op een DNS-fout.
"""

from __future__ import annotations

import ast
import importlib
import tempfile
from pathlib import Path

from django import forms
from django.apps import apps
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from rest_framework import serializers

from api.serializers.webshop_order import OrderCreateSerializer
from core.email_fields import (
    IDN_EMAIL_MESSAGE,
    StrictEmailField,
    StrictEmailSerializerField,
    validate_no_idn_domain,
)
from shop.models import ContactBericht
from tests.architecture_checks import PROJECT_ROOT, iter_python_files

GEWEIGERD = [
    "voornaam.achternaam@outlook.xn--com-uva",
    "voornaam.achternaam@outlook.comļ",
    "klant@xn--bcher-kva.de",
    "klant@XN--bcher-kva.de",
]
GOED = ["voornaam.achternaam@outlook.com", "klant@mail.korenschoof.example", "a.b+c@gmail.com"]

_STANDAARD_MODULES = {"django.forms", "rest_framework.serializers", "rest_framework.fields"}


def _standaard_emailvelden(root: Path) -> list[str]:
    """Plekken buiten de tests die het standaard ``EmailField`` als invoerveld gebruiken.

    Vangt ``forms.EmailField`` / ``serializers.EmailField`` en een directe import
    van ``EmailField`` uit django.forms of DRF. Model-``EmailField`` valt erbuiten:
    dat is opslag, geen voordeur.
    """
    gevonden: list[str] = []
    for pad in sorted(iter_python_files(root)):
        rel = pad.relative_to(root)
        if rel.name.startswith("test") or rel.as_posix() == "core/email_fields.py":
            continue
        try:
            boom = ast.parse(pad.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for knoop in ast.walk(boom):
            if (
                isinstance(knoop, ast.Attribute)
                and knoop.attr == "EmailField"
                and isinstance(knoop.value, ast.Name)
                and knoop.value.id in {"forms", "serializers"}
            ):
                gevonden.append(f"{rel}:{knoop.lineno}")
            elif isinstance(knoop, ast.ImportFrom) and knoop.module in _STANDAARD_MODULES:
                if any(alias.name == "EmailField" for alias in knoop.names):
                    gevonden.append(f"{rel}:{knoop.lineno}")
    return gevonden


def _alle_formklassen(root: Path) -> list[type[forms.BaseForm]]:
    """Importeer elke forms-module van het project en geef alle form-klassen terug.

    Admin-formulieren vallen erbuiten: dat is beheer, geen voordeur voor klanten.
    """
    for pad in iter_python_files(root):
        rel = pad.relative_to(root)
        app_dir = root / rel.parts[0]
        if (app_dir / "apps.py").is_file() and not apps.is_installed(rel.parts[0]):
            continue  # private app die in deze installatie niet geladen is (D5b)
        if rel.name.startswith("forms") and not rel.name.startswith("test"):
            importlib.import_module(".".join(rel.with_suffix("").parts))
    eigen = {pad.relative_to(root).parts[0] for pad in iter_python_files(root)}
    gevonden: list[type[forms.BaseForm]] = []
    te_doen: list[type[forms.BaseForm]] = [forms.BaseForm]
    while te_doen:
        klasse = te_doen.pop()
        te_doen.extend(klasse.__subclasses__())
        module = klasse.__module__
        if module.split(".")[0] in eigen and "admin" not in module and ".test" not in module:
            gevonden.append(klasse)
    return gevonden


def _standaard_emailvelden_in_forms(klassen: list[type[forms.BaseForm]]) -> list[str]:
    """Form-velden die een standaard ``EmailField`` zijn, ook als een ModelForm ze
    uit het model afleidt (``Meta.fields = ["email"]``), wat de AST-scan niet ziet."""
    gevonden: set[str] = set()
    for klasse in klassen:
        for naam, veld in getattr(klasse, "base_fields", {}).items():
            if isinstance(veld, forms.EmailField) and not isinstance(veld, StrictEmailField):
                gevonden.add(f"{klasse.__module__}.{klasse.__name__}.{naam}")
    return sorted(gevonden)


class ValidateNoIdnDomainTest(SimpleTestCase):
    def test_weigert_vreemd_teken_en_punycode(self) -> None:
        for adres in GEWEIGERD:
            with self.subTest(adres=adres), self.assertRaises(ValidationError):
                validate_no_idn_domain(adres)

    def test_laat_gewone_adressen_door(self) -> None:
        for adres in [*GOED, "", "geen-apenstaartje"]:
            with self.subTest(adres=adres):
                validate_no_idn_domain(adres)


class StrictEmailFieldTest(SimpleTestCase):
    def test_form_veld_geeft_een_nette_melding(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            StrictEmailField().clean("voornaam.achternaam@outlook.xn--com-uva")
        self.assertEqual(ctx.exception.messages, [IDN_EMAIL_MESSAGE])

    def test_eigen_invalid_tekst_overschrijft_de_melding_niet(self) -> None:
        veld = StrictEmailField(error_messages={"invalid": "Vul een geldig e-mailadres in."})
        with self.assertRaises(ValidationError) as ctx:
            veld.clean("voornaam.achternaam@outlook.xn--com-uva")
        self.assertEqual(ctx.exception.messages, [IDN_EMAIL_MESSAGE])

    def test_form_veld_laat_gewoon_adres_door(self) -> None:
        self.assertEqual(StrictEmailField().clean(" klant@gmail.com "), "klant@gmail.com")

    def test_standaard_form_veld_liet_het_wel_door(self) -> None:
        # Borgt de aanname achter deze fix: zonder StrictEmailField komt het erdoor.
        self.assertEqual(forms.EmailField().clean("a@outlook.xn--com-uva"), "a@outlook.xn--com-uva")

    def test_serializer_veld_weigert(self) -> None:
        with self.assertRaises(serializers.ValidationError) as ctx:
            StrictEmailSerializerField().run_validation("voornaam.achternaam@outlook.xn--com-uva")
        self.assertEqual(ctx.exception.detail, [IDN_EMAIL_MESSAGE])

    def test_serializer_veld_laat_leeg_toe_als_dat_mag(self) -> None:
        veld = StrictEmailSerializerField(required=False, allow_blank=True, default="")
        self.assertEqual(veld.run_validation(""), "")

    def test_webshop_checkout_weigert_het_adres_van_21_oktober(self) -> None:
        veld = OrderCreateSerializer().fields["customer_email"]
        with self.assertRaises(serializers.ValidationError):
            veld.run_validation("voornaam.achternaam@outlook.xn--com-uva")


class GeenStandaardEmailveldTest(SimpleTestCase):
    """Architectuurregel: elk invoerveld voor e-mail is een strikt veld."""

    def test_geen_standaard_emailveld_in_de_code(self) -> None:
        plekken = _standaard_emailvelden(PROJECT_ROOT)
        if plekken:
            self.fail(
                "Gebruik StrictEmailField / StrictEmailSerializerField uit "
                "core/email_fields.py, niet het standaard EmailField:\n" + "\n".join(plekken)
            )

    def test_self_vangt_attribuut_en_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("from django import forms\nx = forms.EmailField()\n")
            (root / "b.py").write_text("from rest_framework.fields import EmailField\n")
            (root / "test_c.py").write_text("x = forms.EmailField()\n")
            self.assertEqual(_standaard_emailvelden(root), ["a.py:2", "b.py:1"])

    def test_geen_standaard_emailveld_in_een_form_of_modelform(self) -> None:
        plekken = _standaard_emailvelden_in_forms(_alle_formklassen(PROJECT_ROOT))
        if plekken:
            self.fail(
                "Form-veld is een standaard EmailField. Bij een ModelForm: zet "
                '``field_classes = {"email": StrictEmailField}`` in Meta:\n' + "\n".join(plekken)
            )

    def test_self_vangt_modelform_met_afgeleid_emailveld(self) -> None:
        class Open(forms.ModelForm[ContactBericht]):
            class Meta:
                model = ContactBericht
                fields = ["naam", "email"]

        class Dicht(forms.ModelForm[ContactBericht]):
            class Meta:
                model = ContactBericht
                fields = ["naam", "email"]
                field_classes = {"email": StrictEmailField}

        gevonden = _standaard_emailvelden_in_forms([Open, Dicht])
        self.assertEqual(len(gevonden), 1)
        self.assertTrue(gevonden[0].endswith("Open.email"))
