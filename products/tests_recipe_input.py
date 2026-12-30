"""Receptimport gebruikt expliciete, zelfgemaakte bestanden met echte test-ID's."""

from __future__ import annotations

import copy
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import override_settings

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Product
from products.tests_services_receptinhoud import INHOUD


class RecipeInputTests(TwoTenantTestCase):
    def test_both_commands_require_explicit_tenant_and_file_before_handler(self) -> None:
        for command in ("vul_receptinhoud", "vul_receptkoppeling"):
            for options, missing in (
                ({"tenant": self.tenant.slug}, "--bestand"),
                ({"bestand": "test.json"}, "--tenant"),
            ):
                with self.subTest(command=command, missing=missing):
                    with patch(
                        f"products.management.commands.{command}.Command.handle", return_value=None
                    ) as handler:
                        with (
                            self.assertNumQueries(0),
                            self.assertRaisesMessage(CommandError, missing),
                        ):
                            call_command(command, **options)
                        handler.assert_not_called()

    def _import_pair(self, *, relative: bool) -> None:
        # Bewust één roundtrip: twee bestandsvormen moeten dezelfde receptdoelen behouden.
        recipes = [
            Product.objects.create(tenant=self.tenant, name=f"Testrecept {i}", is_digitaal=True)
            for i in range(2)
        ]
        ingredients = [
            Product.objects.create(tenant=self.tenant, name=f"Testingredient {i}") for i in range(2)
        ]
        contents = [
            copy.deepcopy(INHOUD),
            {**copy.deepcopy(INHOUD), "duur": "Een testdag", "gereedschap": ["testkom"]},
        ]
        data = {
            str(recipe.pk): {"naam": recipe.name, "recept": content}
            for recipe, content in zip(recipes, contents, strict=True)
        }
        links = {
            str(recipes[0].pk): {"naam": recipes[0].name, "producten": [p.pk for p in ingredients]},
            str(recipes[1].pk): {"naam": recipes[1].name, "producten": [ingredients[1].pk]},
        }
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=Path(directory)):
            for command, payload in (("vul_receptinhoud", data), ("vul_receptkoppeling", links)):
                path = Path(directory) / f"{command}.json"
                path.write_text(json.dumps({"recepten": payload}), encoding="utf-8")
                options = {
                    "tenant": self.tenant.slug,
                    "bestand": path.name if relative else str(path),
                    "stdout": StringIO(),
                }
                before = ActivityLog.objects.filter(tenant=self.tenant).count()
                call_command(command, **options)
                self.assertEqual(ActivityLog.objects.filter(tenant=self.tenant).count(), before)
                call_command(command, apply=True, **options)
        for recipe, content in zip(recipes, contents, strict=True):
            recipe.refresh_from_db()
            self.assertEqual(recipe.recept_inhoud, content)
            self.assertEqual(
                set(recipe.producten_in_recept.values_list("pk", flat=True)),
                set(links[str(recipe.pk)]["producten"]),
            )
        self.assertEqual(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action__in=["receptinhoud_ingelezen", "receptkoppeling_ingelezen"],
            ).count(),
            4,
        )

    def test_pair_with_absolute_files(self) -> None:
        self._import_pair(relative=False)

    def test_pair_with_relative_files(self) -> None:
        self._import_pair(relative=True)
