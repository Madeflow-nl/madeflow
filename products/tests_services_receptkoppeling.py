"""Tests voor de receptkoppeling: infoloop recept en product (docs/features/winkelpaginas.md)."""

from __future__ import annotations

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import transaction

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Product
from products.services.receptkoppeling import producten_in, recepten_met, zet_receptproducten


class ReceptkoppelingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True
        )
        self.lennox = Product.objects.create(tenant=self.tenant, name="Lennox")
        self.rogge = Product.objects.create(tenant=self.tenant, name="Roggemeel")

    def test_koppelen_en_beide_kanten_lezen(self) -> None:
        zet_receptproducten(self.recept, [self.lennox.pk, self.rogge.pk])
        self.assertEqual(set(producten_in(self.recept)), {self.lennox, self.rogge})
        self.assertEqual(list(recepten_met(self.lennox)), [self.recept])

    def test_opnieuw_zetten_vervangt(self) -> None:
        zet_receptproducten(self.recept, [self.lennox.pk, self.rogge.pk])
        zet_receptproducten(self.recept, [self.rogge.pk])
        self.assertEqual(list(producten_in(self.recept)), [self.rogge])

    def test_alleen_een_recept_heeft_producten(self) -> None:
        with self.assertRaises(ValidationError):
            zet_receptproducten(self.lennox, [self.rogge.pk])

    def test_product_van_andere_tenant_geweigerd(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim")
        with self.assertRaises(ValidationError):
            zet_receptproducten(self.recept, [self.lennox.pk, vreemd.pk])
        self.assertFalse(self.recept.producten_in_recept.exists())

    def test_grendel_vangt_ook_directe_toevoeging(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim")
        with self.assertRaises(ValidationError), transaction.atomic():
            self.recept.producten_in_recept.add(vreemd)
        with self.assertRaises(ValidationError), transaction.atomic():
            vreemd.in_recepten.add(self.recept)
        with self.assertRaises(ValidationError), transaction.atomic():
            self.recept.producten_in_recept.add(self.recept)
        self.assertFalse(self.recept.producten_in_recept.exists())

    def test_verborgen_recept_en_product_vallen_weg(self) -> None:
        zet_receptproducten(self.recept, [self.lennox.pk, self.rogge.pk])
        self.rogge.is_archived = True
        self.rogge.save()
        self.assertEqual(list(producten_in(self.recept)), [self.lennox])
        self.recept.is_active = False
        self.recept.save()
        self.assertEqual(list(recepten_met(self.lennox)), [])


class VulReceptkoppelingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True
        )
        self.lennox = Product.objects.create(tenant=self.tenant, name="Lennox")
        self.map = tempfile.TemporaryDirectory()
        self.bestand = Path(self.map.name) / "koppeling.json"

    def tearDown(self) -> None:
        self.map.cleanup()
        super().tearDown()

    def _schrijf(self, recepten: dict[str, object]) -> None:
        self.bestand.write_text(json.dumps({"recepten": recepten}), encoding="utf-8")

    def _run(self, *args: str) -> str:
        uit = StringIO()
        call_command(
            "vul_receptkoppeling",
            "--tenant",
            self.tenant.slug,
            "--bestand",
            str(self.bestand),
            *args,
            stdout=uit,
        )
        return uit.getvalue()

    def test_voorstel_en_toepassen(self) -> None:
        self._schrijf({str(self.recept.pk): {"naam": "Masteluin", "producten": [self.lennox.pk]}})
        self.assertIn("+ ", self._run())
        self.assertFalse(self.recept.producten_in_recept.exists())
        self._run("--apply")
        self.assertEqual(list(self.recept.producten_in_recept.all()), [self.lennox])
        self.assertTrue(ActivityLog.objects.filter(action="receptkoppeling_ingelezen").exists())
        self.assertIn("niets te doen", self._run())

    def test_vreemd_product_stopt_alles(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim")
        tweede = Product.objects.create(tenant=self.tenant, name="Tweede, recept", is_digitaal=True)
        self._schrijf(
            {
                str(tweede.pk): {"naam": "Tweede", "producten": [self.lennox.pk]},
                str(self.recept.pk): {"naam": "Masteluin", "producten": [vreemd.pk]},
            }
        )
        with self.assertRaises(CommandError):
            self._run("--apply")
        self.assertFalse(tweede.producten_in_recept.exists())

    def test_onbekend_recept_stopt(self) -> None:
        self._schrijf({"999999": {"naam": "Weg", "producten": []}})
        with self.assertRaises(CommandError):
            self._run()
