"""Ochtendstand van de SnelStart-koppeling (`snelstart_ochtend`) en de regels in de ochtendronde."""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase
from django.utils import timezone

from core.test_base import FrozenTimeMixin, alleen_intern
from orders.models import AccountingDriftFinding
from orders.services.providers import snelstart_calls
from orders.tests_snelstart_sync import SnelStartTestBase

CONTROLE = Path(__file__).resolve().parent.parent / "deploy" / "beveiligingsmelding" / "controle.py"


def _controle() -> Any:
    spec = importlib.util.spec_from_file_location("controle", CONTROLE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OchtendCommandTests(FrozenTimeMixin, SnelStartTestBase):
    """Klok vast op woensdag 6 mei 2026: de ochtendstand gaat over dinsdag 5 mei."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def _stand(self) -> dict[str, Any]:
        out = StringIO()
        call_command("snelstart_ochtend", stdout=out)
        (stand,) = json.loads(out.getvalue())
        return dict(stand)

    def test_rustige_nacht(self) -> None:
        stand = self._stand()
        self.assertEqual(stand["bakkerij"], self.tenant.slug)
        self.assertEqual(stand["dag"], "2026-05-05")
        self.assertEqual(stand["aanroepen"], {"total": 0, "errors": 0, "rate_limited": 0})
        self.assertFalse(stand["koppelfout"])
        self.assertEqual(
            [stand[k] for k in ("niet_aangekomen", "facturen_mislukt", "ontvangsten_mislukt")],
            [0, 0, 0],
        )

    def test_fouten_van_gisteren_en_een_koppelfout(self) -> None:
        config = MagicMock(tenant_id=self.tenant.pk)
        gisteren = date(2026, 5, 5)
        with patch(
            "orders.services.providers.snelstart_calls.timezone.localdate", return_value=gisteren
        ):
            snelstart_calls.record(config, 200)
            snelstart_calls.record(config, 400)
        snelstart_calls.record(config, 500)  # vandaag: hoort bij de stand van morgen
        self.config.last_error = "De koppelsleutel is geweigerd."
        self.config.save(update_fields=["last_error"])
        stand = self._stand()
        self.assertEqual(stand["aanroepen"], {"total": 2, "errors": 1, "rate_limited": 0})
        self.assertTrue(stand["koppelfout"])

    def test_eindtoets_van_deze_maand(self) -> None:
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type="snelstart_month",
            record_id=1,
            record_date=date(2026, 5, 1),
            status="amount_mismatch",
            checked_at=timezone.now(),
        )
        self.assertEqual(self._stand()["eindtoets"], "amount_mismatch")

    def test_geen_koppeling_geen_regel(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])
        out = StringIO()
        call_command("snelstart_ochtend", stdout=out)
        self.assertEqual(json.loads(out.getvalue()), [])


@alleen_intern
class OchtendRegelTests(SimpleTestCase):
    STAND = {
        "bakkerij": "snelstart-test",
        "dag": "2026-12-04",
        "aanroepen": {"total": 120, "errors": 0, "rate_limited": 0},
        "koppelfout": False,
        "niet_aangekomen": 0,
        "facturen_mislukt": 0,
        "ontvangsten_mislukt": 0,
        "eindtoets": "ok",
    }

    def test_alles_goed_is_geen_zorg(self) -> None:
        regels, zorg = _controle()._snelstart_regels("canary", [self.STAND])
        self.assertEqual(
            regels, ["canary: SnelStart snelstart-test 2026-12-04: 120 aanroepen, alles goed"]
        )
        self.assertFalse(zorg)

    def test_elke_afwijking_is_zorg(self) -> None:
        stand = {
            **self.STAND,
            "aanroepen": {"total": 120, "errors": 2, "rate_limited": 1},
            "koppelfout": True,
            "niet_aangekomen": 3,
            "eindtoets": "missing",
        }
        regels, zorg = _controle()._snelstart_regels("canary", [stand])
        self.assertTrue(zorg)
        for stuk in (
            "2 fout",
            "1 limiet",
            "koppeling geeft een fout",
            "3 boekingen",
            "eindtoets missing",
        ):
            self.assertIn(stuk, regels[0])

    def test_installatie_zonder_snelstart(self) -> None:
        self.assertEqual(_controle()._snelstart_regels("demo", None), ([], False))
