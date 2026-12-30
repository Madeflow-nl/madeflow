"""De takenlijst (core/planning.py) is de enige bron van de geplande taken.

Zolang cron en Beat naast elkaar bestaan, moeten de vier crontabs, de geldlijst in de wrapper
en het architectuur-dashboard exact de takenlijst volgen. Zie docs/features/geplande-taken.md.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.core.management import get_commands
from django.test import SimpleTestCase

from core import planning
from core.test_base import INTERNE_CHECKOUT, vereist_app

ROOT = Path(__file__).resolve().parent.parent
CRONTABS = {
    planning.HLW: ROOT / "scripts" / "crontab",
    planning.KLANTEN: ROOT / "deploy" / "installaties" / "klanten.crontab",
    planning.DEMO: ROOT / "deploy" / "installaties" / "demo.crontab",
    planning.ZELF: ROOT / "deploy" / "zelf" / "crontab",
}
# In de open versie staat alleen de crontab van een eigen installatie (deploy/zelf).
if not INTERNE_CHECKOUT:
    CRONTABS = {profiel: pad for profiel, pad in CRONTABS.items() if pad.exists()}
_REGEL = re.compile(r"^(\S+ \S+ \S+ \S+ \S+) /app/scripts/run_cron_command\.sh (.+?) >> ")


def _crontab_taken(pad: Path) -> set[tuple[str, str]]:
    gevonden = set()
    for regel in pad.read_text().splitlines():
        m = _REGEL.match(regel)
        if m and m.group(2).split()[0] not in planning.ALLEEN_CRON:
            gevonden.add((m.group(1), m.group(2)))
    return gevonden


class TakenlijstGelijkAanCrontabTest(SimpleTestCase):
    def test_elke_crontab_volgt_de_takenlijst_van_zijn_profiel(self) -> None:
        for profiel, pad in CRONTABS.items():
            with self.subTest(profiel=profiel):
                verwacht = {
                    (t.schema, t.regel) for t in planning.taken_voor(profiel) if not t.alleen_beat
                }
                self.assertEqual(_crontab_taken(pad), verwacht)

    def test_audits_staan_alleen_in_de_hlw_crontab(self) -> None:
        for profiel, pad in CRONTABS.items():
            tekst = pad.read_text()
            for command in planning.ALLEEN_CRON_HLW:
                with self.subTest(profiel=profiel, command=command):
                    self.assertEqual(command in tekst, profiel == planning.HLW)

    def test_besluiten_21_dec_zitten_erin(self) -> None:
        hlw = {t.command for t in planning.taken_voor(planning.HLW)}
        self.assertNotIn("mirror_accounting", hlw)
        self.assertNotIn("refresh_demo_orders", hlw)
        self.assertIn(
            "refresh_demo_orders", {t.command for t in planning.taken_voor(planning.DEMO)}
        )
        self.assertEqual(planning.taak("generate_recurring_orders").schema, "4 * * * *")


class TakenlijstZelfTest(SimpleTestCase):
    def test_elk_command_bestaat(self) -> None:
        bekend = get_commands()
        for t in planning.TAKEN:
            with self.subTest(taak=t.naam):
                self.assertIn(t.command, bekend)

    def test_namen_uniek_en_onbekende_naam_faalt(self) -> None:
        self.assertEqual(len({t.naam for t in planning.TAKEN}), len(planning.TAKEN))
        with self.assertRaises(KeyError):
            planning.taak("rm -rf")

    def test_onbekend_profiel_faalt(self) -> None:
        with self.assertRaises(ValueError):
            planning.taken_voor("prod")

    def test_slotnaam_gelijk_aan_wrapper(self) -> None:
        t = planning.taak("cleanup_old_activity_logs")
        self.assertEqual(t.slot, "cleanup_old_activity_logs_--apply")


class GeldlijstGelijkAanWrapperTest(SimpleTestCase):
    def test_wrapper_kent_precies_de_geldtaken(self) -> None:
        tekst = (ROOT / "scripts" / "run_cron_command.sh").read_text()
        blok = tekst.split('case "$1" in', 2)[2].split(") geldtaak=ja", 1)[0]
        in_wrapper = set(re.findall(r"[a-z_]+", blok))
        self.assertEqual(in_wrapper, set(planning.GELD_COMMANDS))
        self.assertEqual(len(planning.GELD_COMMANDS), 12)


class DashboardVolgtTakenlijstTest(SimpleTestCase):
    @vereist_app("platform_admin")
    def test_schema_op_het_dashboard_gelijk_aan_de_takenlijst(self) -> None:
        from platform_admin.architecture_cron import CRON_JOBS

        per_command: dict[str, set[str]] = {}
        for t in planning.TAKEN:
            per_command.setdefault(t.command, set()).add(t.schema)
        for job in CRON_JOBS:
            naam = job["name"]
            if naam == "backup_db.sh" or naam in planning.ALLEEN_CRON:
                continue
            with self.subTest(job=naam):
                self.assertIn(job["schedule"], per_command.get(naam, set()))
