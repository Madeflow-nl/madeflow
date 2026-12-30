"""Tests voor de upload-voordeur + parse-commando (COMMIT_7).

Dekt: superuser-upload maakt RecipeImport + kickt het parse-commando (gemockt),
gate dicht voor niet-superuser, bestand-validatie (type/size/tenant) via de
serializer, tenant-binding op de doel-tenant, de poll-status, en het
parse-commando (golden via gemockte client + fail-closed zonder key).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse

from core.test_base import TwoTenantTestCase, alleen_linux_xlsx
from recipes.models_convention import BakerRecipeConvention, GoldenConventionCase
from recipes.models_import import RecipeImport

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "recepten_import"
GOLDEN: dict[str, Any] = json.loads((FIXTURES / "golden_zaterdag.json").read_text())

KICK = "recipes.views.recipe_import.kick_parse"


class _FakeClient:
    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        return self._response


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RecipeImportUploadTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("recimport_super", "su@x.nl", "pw123456")
        self.su = Client()
        self.su.force_login(self.superuser)
        self.upload_url = reverse("recipes:recipe_import_upload")

    def _excel(self) -> SimpleUploadedFile:
        return SimpleUploadedFile("zaterdag.xlsx", (FIXTURES / "zaterdag.xlsx").read_bytes())

    @alleen_linux_xlsx
    @mock.patch(KICK)
    def test_superuser_upload_creates_import_and_kicks(self, kick: mock.Mock) -> None:
        resp = self.su.post(
            self.upload_url, {"source_file": self._excel(), "tenant_id": self.tenant.pk}
        )

        self.assertEqual(resp.status_code, 201)
        imp = RecipeImport.objects.for_tenant(self.tenant).get(pk=resp.json()["import_id"])
        self.assertEqual(imp.status, "parsing")
        self.assertEqual(imp.kind, "excel")
        self.assertEqual(imp.created_by, self.superuser)
        kick.assert_called_once_with(imp.pk)

    @alleen_linux_xlsx
    @mock.patch(KICK)
    def test_tenant_binding_landt_op_gekozen_tenant(self, kick: mock.Mock) -> None:
        resp = self.su.post(
            self.upload_url, {"source_file": self._excel(), "tenant_id": self.other_tenant.pk}
        )

        self.assertEqual(resp.status_code, 201)
        imp = RecipeImport.objects.for_tenant(self.other_tenant).get(pk=resp.json()["import_id"])
        self.assertEqual(imp.tenant, self.other_tenant)
        self.assertEqual(RecipeImport.objects.for_tenant(self.tenant).count(), 0)

    @mock.patch(KICK)
    def test_niet_superuser_403_geen_import(self, kick: mock.Mock) -> None:
        # self.client is ingelogd als self.user (tenant-owner, geen superuser).
        resp = self.client.post(
            self.upload_url, {"source_file": self._excel(), "tenant_id": self.tenant.pk}
        )

        self.assertIn(resp.status_code, (302, 403))
        self.assertEqual(RecipeImport.objects.for_tenant(self.tenant).count(), 0)
        kick.assert_not_called()

    @mock.patch(KICK)
    def test_verkeerd_bestandstype_400(self, kick: mock.Mock) -> None:
        bad = SimpleUploadedFile("recept.txt", b"gewoon tekst")
        resp = self.su.post(self.upload_url, {"source_file": bad, "tenant_id": self.tenant.pk})

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(RecipeImport.objects.for_tenant(self.tenant).count(), 0)
        kick.assert_not_called()

    @mock.patch(KICK)
    @mock.patch("recipes.serializers.recipe_import.MAX_UPLOAD_BYTES", 5)
    def test_te_groot_bestand_400(self, kick: mock.Mock) -> None:
        big = SimpleUploadedFile("groot.xlsx", b"meer dan vijf bytes")
        resp = self.su.post(self.upload_url, {"source_file": big, "tenant_id": self.tenant.pk})

        self.assertEqual(resp.status_code, 400)
        kick.assert_not_called()

    @mock.patch(KICK)
    def test_onbekende_tenant_400(self, kick: mock.Mock) -> None:
        resp = self.su.post(self.upload_url, {"source_file": self._excel(), "tenant_id": 999999})

        self.assertEqual(resp.status_code, 400)
        kick.assert_not_called()

    @alleen_linux_xlsx
    @mock.patch(KICK)
    def test_poll_leest_status_uit_db(self, kick: mock.Mock) -> None:
        resp = self.su.post(
            self.upload_url, {"source_file": self._excel(), "tenant_id": self.tenant.pk}
        )
        import_id = resp.json()["import_id"]

        poll = self.su.get(reverse("recipes:recipe_import_poll", args=[import_id]))
        self.assertEqual(poll.status_code, 200)
        self.assertEqual(poll.json()["status"], "parsing")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ParseCommandTests(TwoTenantTestCase):
    def _make_record(self) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="zaterdag.xlsx",
            source_file=SimpleUploadedFile(
                "zaterdag.xlsx", (FIXTURES / "zaterdag.xlsx").read_bytes()
            ),
            kind="excel",
        )

    @alleen_linux_xlsx
    @mock.patch("recipes.services.recipe_import.parse.default_client")
    def test_command_schrijft_review_met_golden(self, default_client: mock.Mock) -> None:
        default_client.return_value = _FakeClient(GOLDEN)
        imp = self._make_record()

        call_command("parse_recipe_import", imp.pk)

        imp.refresh_from_db()
        self.assertEqual(imp.status, "review")
        self.assertEqual(len(imp.raw_parse["recipes"]), 8)
        self.assertEqual(len(imp.raw_parse["components"]), 3)

    def test_command_fail_closed_zonder_key(self) -> None:
        imp = self._make_record()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}, clear=False):
            call_command("parse_recipe_import", imp.pk)

        imp.refresh_from_db()
        self.assertEqual(imp.status, "error")
        self.assertTrue(imp.error_message)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RecipeImportStartPageTests(TwoTenantTestCase):
    """De upload-voordeur: GET-pagina met bakker-keuze + bestand, superuser-gated."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("ristart_super", "su2@x.nl", "pw123456")
        self.su = Client()
        self.su.force_login(self.superuser)
        self.start_url = reverse("recipes:recipe_import_start")

    def test_get_rendert_met_bakkers(self) -> None:
        resp = self.su.get(self.start_url)

        self.assertEqual(resp.status_code, 200)
        # De doel-tenant staat als optie in de dropdown.
        self.assertContains(resp, self.tenant.name)
        # Het uploadformulier post naar het upload-endpoint.
        self.assertContains(resp, reverse("recipes:recipe_import_upload"))

    def test_gate_blokkeert_niet_superuser(self) -> None:
        # self.client is ingelogd als self.user (tenant-owner, geen superuser).
        resp = self.client.get(self.start_url)
        self.assertIn(resp.status_code, (302, 403))


class ConfirmConventionEndpointTests(TwoTenantTestCase):
    """De bevestig-conventie-buitendeur: tenant-profiel + geanonimiseerde bibliotheek (8b)."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("riconv_super", "su3@x.nl", "pw123456")
        self.su = Client()
        self.su.force_login(self.superuser)
        self.imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse={
                "recipes": [
                    {
                        "name": "Brood",
                        "ingredients": [
                            {"ingredient_name": "Bloem", "is_flour": True},
                            {"ingredient_name": "Water", "is_flour": False},
                        ],
                    }
                ],
                "components": [],
            },
        )
        self.url = reverse("recipes:recipe_import_confirm_convention", args=[self.imp.pk])

    def _post(self, body: dict[str, Any]) -> Any:
        return self.su.post(self.url, data=json.dumps(body), content_type="application/json")

    def test_bevestigen_schrijft_profiel_en_golden_case(self) -> None:
        resp = self._post(
            {"summary": "Alle bloem 100%", "flour_basis": "total_flour", "recipe_type": "dough"}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(BakerRecipeConvention.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(GoldenConventionCase.objects.count(), 1)

    def test_lege_zin_400_niets_opgeslagen(self) -> None:
        resp = self._post({"summary": ""})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(BakerRecipeConvention.objects.for_tenant(self.tenant).count(), 0)
        self.assertEqual(GoldenConventionCase.objects.count(), 0)

    def test_niet_superuser_geblokkeerd(self) -> None:
        resp = self.client.post(
            self.url, data=json.dumps({"summary": "x"}), content_type="application/json"
        )
        self.assertIn(resp.status_code, (302, 403))
