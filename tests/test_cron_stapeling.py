"""scripts/run_cron_command.sh stapelt geen runs (24 nov 2026) en houdt een globaal maximum (21 dec 2026).

Toen startten twee crons om 18:00 samen ~40 Django-processen van ~100 MB; die raakten niet
klaar en elke ronde kwam erbij, tot de backoffice onbereikbaar was. Nu draait elke taak
onder een eigen slot (flock -n) en een tijdslimiet. Draait waar flock bestaat (de image).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase

from core.test_base import INTERNE_CHECKOUT, alleen_intern

ROOT = Path(__file__).resolve().parent.parent
WRAPPER = (ROOT / "scripts" / "run_cron_command.sh").read_text()
_BACKUP_PAD = ROOT / "scripts" / "backup_db.sh"
BACKUP = _BACKUP_PAD.read_text() if _BACKUP_PAD.exists() else ""


class _WrapperBasis(SimpleTestCase):
    """Wrapper in een tijdelijke map met een neppe python (setUp/_start gedeeld)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "env.cron").write_text("")
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        # Neppe python: schrijft een regel en slaapt zo lang als SLAAP zegt.
        nep = bin_dir / "python"
        nep.write_text('#!/bin/sh\necho "RUN $*" >> "$LOG"\nsleep "${SLAAP:-0}"\n')
        nep.chmod(0o755)
        script = WRAPPER.replace("/app/.env.cron", str(self.dir / "env.cron"))
        script = script.replace("cd /app", f'cd "{self.dir}"')
        self.script = self.dir / "run_cron_command.sh"
        self.script.write_text(script)
        self.log = self.dir / "runs.log"
        self.env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "LOG": str(self.log),
            "CRON_SLOTMAP": str(self.dir),
        }

    def _wacht_tot_hij_draait(self, taak: str, deadline: float = 20) -> None:
        """Wacht op de RUN-regel van de neppe python: dan houdt de wrapper zijn sloten vast.

        Geen vaste sleep: onder de volle parallelle run kan het starten langer duren.
        """
        eind = time.monotonic() + deadline
        while time.monotonic() < eind:
            if self.log.exists() and f"run_cron {taak}" in self.log.read_text():
                return
            time.sleep(0.05)
        self.fail(f"{taak} draaide niet binnen {deadline}s")

    def _start(self, *args: str, **extra: str) -> subprocess.Popen[str]:
        return subprocess.Popen(  # noqa: S603 - vast script uit de repo, tijdelijke map
            ["/bin/sh", str(self.script), *args],
            env={**self.env, **extra},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )


@skipUnless(shutil.which("flock") and shutil.which("timeout"), "flock/timeout ontbreken")
class CronSlotTests(_WrapperBasis):
    def test_tweede_run_van_dezelfde_taak_wordt_overgeslagen(self) -> None:
        eerste = self._start("send_order_reminders", SLAAP="8")
        self._wacht_tot_hij_draait("send_order_reminders")
        tweede = self._start("send_order_reminders")
        uit, _ = tweede.communicate(timeout=10)
        eerste.communicate(timeout=30)
        self.assertEqual(tweede.returncode, 0)
        self.assertIn("CRON_OVERGESLAGEN: send_order_reminders", uit)
        self.assertEqual(self.log.read_text().count("RUN"), 1)

    def test_andere_taak_loopt_gewoon_door(self) -> None:
        eerste = self._start("send_order_reminders", SLAAP="3")
        self._wacht_tot_hij_draait("send_order_reminders")
        tweede = self._start("check_pending_payments")
        tweede.communicate(timeout=10)
        eerste.communicate(timeout=30)
        self.assertEqual(self.log.read_text().count("RUN"), 2)

    def test_exitcode_van_de_taak_blijft_behouden(self) -> None:
        nep = self.dir / "bin" / "python"
        nep.write_text("#!/bin/sh\nexit 3\n")
        proces = self._start("send_order_reminders")
        proces.communicate(timeout=10)
        self.assertEqual(proces.returncode, 3)

    def test_vertraging_uit_de_omgeving(self) -> None:
        (self.dir / "env.cron").write_text("CRON_VERTRAGING='2'\n")
        begin = time.monotonic()
        self._start("send_order_reminders").communicate(timeout=10)
        self.assertGreaterEqual(time.monotonic() - begin, 2)


class CronWrapperTekstTests(SimpleTestCase):
    def test_tijdslimiet_op_elke_taak(self) -> None:
        self.assertIn('timeout -k 60 "$limiet" python manage.py run_cron "$@"', WRAPPER)

    @alleen_intern
    def test_backup_stapelt_ook_niet(self) -> None:
        self.assertIn("flock -n 9", BACKUP)


@skipUnless(shutil.which("flock") and shutil.which("timeout"), "flock/timeout ontbreken")
class CronAfgebrokenTests(_WrapperBasis):
    """21 dec 2026: de kernel schoot generate_invoices af (OOM, rc 137) en niets meldde het."""

    def _nep_python(self, inhoud: str) -> None:
        nep = self.dir / "bin" / "python"
        nep.write_text("#!/bin/sh\n" + inhoud)
        nep.chmod(0o755)

    def test_sigkill_wordt_gelogd_en_gemeld(self) -> None:
        # De taak zelf sterft aan SIGKILL; de melding (een vers proces) loopt gewoon.
        self._nep_python('echo "RUN $*" >> "$LOG"\ncase "$2" in run_cron) kill -9 $$ ;; esac\n')
        proces = self._start("generate_invoices")
        uit, _ = proces.communicate(timeout=20)
        self.assertEqual(proces.returncode, 137)
        self.assertIn("CRON_AFGEBROKEN: generate_invoices rc=137, signaal 9", uit)
        runs = self.log.read_text()
        self.assertIn("RUN manage.py meld_cron_afgebroken --rc 137 -- generate_invoices", runs)

    def test_foutcode_wordt_ook_gemeld(self) -> None:
        self._nep_python('echo "RUN $*" >> "$LOG"\ncase "$2" in run_cron) exit 3 ;; esac\n')
        uit, _ = self._start("send_order_reminders").communicate(timeout=20)
        self.assertIn("CRON_AFGEBROKEN: send_order_reminders rc=3, exitcode 3", uit)
        self.assertIn("meld_cron_afgebroken --rc 3 -- send_order_reminders", self.log.read_text())

    def test_geslaagde_run_meldt_niets(self) -> None:
        uit, _ = self._start("send_order_reminders").communicate(timeout=20)
        self.assertNotIn("CRON_AFGEBROKEN", uit)
        self.assertNotIn("meld_cron_afgebroken", self.log.read_text())

    def test_kwartiertaak_krijgt_hogere_oom_score_factuurrun_niet(self) -> None:
        score = self.dir / "oom_score_adj"
        self._start("send_order_reminders", CRON_OOM_SCORE_PAD=str(score)).communicate(timeout=20)
        self.assertEqual(score.read_text().strip(), "500")
        score.unlink()
        self._start("generate_invoices", CRON_OOM_SCORE_PAD=str(score)).communicate(timeout=20)
        self.assertFalse(score.exists())


@skipUnless(shutil.which("flock") and shutil.which("timeout"), "flock/timeout ontbreken")
class CronGlobaalSlotTests(_WrapperBasis):
    """21 dec 2026: hooguit CRON_MAX_TEGELIJK Django-taken tegelijk, nooit stil overgeslagen."""

    def test_derde_taak_wacht_tot_er_een_slot_vrij_is(self) -> None:
        begin = time.monotonic()
        lopers = [
            self._start(taak, SLAAP="3", CRON_MAX_TEGELIJK="2", CRON_SLOT_WACHTTIJD="30")
            # Drie gewone taken: een geldtaak (zoals check_pending_payments sinds 26 dec) pakt
            # zijn eigen slot en telt niet mee voor het maximum.
            for taak in ("send_order_reminders", "leg_bereiding_vast", "sluit_winkeldag")
        ]
        for loper in lopers:
            loper.communicate(timeout=30)
            self.assertEqual(loper.returncode, 0)
        self.assertEqual(self.log.read_text().count("RUN manage.py run_cron"), 3)
        # Twee rondes van 3 s: de derde startte pas na een van de eerste twee.
        self.assertGreaterEqual(time.monotonic() - begin, 6)

    def test_geen_slot_binnen_de_wachttijd_wordt_gelogd_en_gemeld(self) -> None:
        # De tweede wacht hooguit 1 s plus één jitterslaap (< 4 s); de eerste houdt het slot langer.
        eerste = self._start("send_order_reminders", SLAAP="8", CRON_MAX_TEGELIJK="1")
        self._wacht_tot_hij_draait("send_order_reminders")
        tweede = self._start("leg_bereiding_vast", CRON_MAX_TEGELIJK="1", CRON_SLOT_WACHTTIJD="1")
        uit, _ = tweede.communicate(timeout=20)
        eerste.communicate(timeout=30)
        self.assertEqual(tweede.returncode, 75)
        self.assertIn("CRON_GEEN_SLOT: leg_bereiding_vast geen vrij slot na 1s (max 1)", uit)
        runs = self.log.read_text()
        self.assertNotIn("run_cron leg_bereiding_vast", runs)
        self.assertIn("meld_cron_afgebroken --rc 75 -- leg_bereiding_vast", runs)

    def test_geldtaak_heeft_een_eigen_slot(self) -> None:
        # De tweede wacht hooguit 1 s plus één jitterslaap (< 4 s); de eerste houdt het slot langer.
        eerste = self._start("send_order_reminders", SLAAP="8", CRON_MAX_TEGELIJK="1")
        self._wacht_tot_hij_draait("send_order_reminders")
        geld = self._start("generate_invoices", CRON_MAX_TEGELIJK="1", CRON_SLOT_WACHTTIJD="0")
        uit, _ = geld.communicate(timeout=20)
        eerste.communicate(timeout=30)
        self.assertEqual(geld.returncode, 0, uit)
        self.assertIn("run_cron generate_invoices", self.log.read_text())

    def test_slot_komt_vrij_als_de_taak_klaar_is(self) -> None:
        for _ in range(3):
            proces = self._start(
                "send_order_reminders", CRON_MAX_TEGELIJK="1", CRON_SLOT_WACHTTIJD="0"
            )
            proces.communicate(timeout=20)
            self.assertEqual(proces.returncode, 0)
        self.assertEqual(self.log.read_text().count("RUN manage.py run_cron"), 3)


class CronGlobaalSlotTekstTests(SimpleTestCase):
    def test_standaard_maximum_en_wachttijd(self) -> None:
        self.assertIn("max=${CRON_MAX_TEGELIJK:-4}", WRAPPER)
        self.assertIn("wachttijd=${CRON_SLOT_WACHTTIJD:-600}", WRAPPER)

    def test_maximum_bereikt_de_cron_via_de_whitelist(self) -> None:
        entrypoint = (ROOT / "entrypoint.cron.sh").read_text()
        self.assertIn("    CRON_MAX_TEGELIJK \\\n", entrypoint)

    def test_meldreden_voor_geen_slot(self) -> None:
        from core.management.commands.meld_cron_afgebroken import RC_GEEN_SLOT, _reden

        self.assertEqual(RC_GEEN_SLOT, 75)
        self.assertIn("geen vrij cron-slot", _reden(75))


# Hooguit zoveel starts op één minuut, gerekend alsof alle dag-, week- en maandvelden
# samenvallen (1 januari op een vrijdag): de strengste lezing.
MAX_STARTS_PER_MINUUT = 3
CRONTABS: tuple[Path, ...] = (
    ROOT / "scripts" / "crontab",
    ROOT / "deploy" / "installaties" / "klanten.crontab",
    ROOT / "deploy" / "installaties" / "demo.crontab",
    ROOT / "deploy" / "zelf" / "crontab",
)
# In de open versie staat alleen de crontab van een eigen installatie (deploy/zelf).
if not INTERNE_CHECKOUT:
    CRONTABS = tuple(pad for pad in CRONTABS if pad.exists())


def _veld(tekst: str, laag: int, hoog: int) -> set[int]:
    waarden: set[int] = set()
    for deel in tekst.split(","):
        bereik, _, stap = deel.partition("/")
        if bereik == "*":
            van, tot = laag, hoog
        elif "-" in bereik:
            van, tot = (int(x) for x in bereik.split("-"))
        else:
            van = tot = int(bereik)
            if stap:
                tot = hoog
        waarden.update(range(van, tot + 1, int(stap or 1)))
    return waarden


def _starts(pad: Path) -> dict[tuple[int, int], list[str]]:
    per_minuut: dict[tuple[int, int], list[str]] = {}
    for regel in pad.read_text().splitlines():
        if not regel.strip() or regel.startswith(("#", "TZ=")):
            continue
        velden = regel.split(None, 5)
        for uur in _veld(velden[1], 0, 23):
            for minuut in _veld(velden[0], 0, 59):
                per_minuut.setdefault((uur, minuut), []).append(velden[5].split(" >>")[0])
    return per_minuut


class CrontabSpreidingTests(SimpleTestCase):
    """21 dec 2026: op :00 startten 13 Django-processen tegelijk; de container liep vol."""

    def test_veldlezer(self) -> None:
        self.assertEqual(_veld("1-59/15", 0, 59), {1, 16, 31, 46})
        self.assertEqual(_veld("*/30", 0, 59), {0, 30})
        self.assertEqual(_veld("5", 0, 59), {5})
        self.assertEqual(len(_veld("*", 0, 23)), 24)

    def test_hooguit_drie_starts_per_minuut(self) -> None:
        for pad in CRONTABS:
            for (uur, minuut), taken in _starts(pad).items():
                self.assertLessEqual(
                    len(taken), MAX_STARTS_PER_MINUUT, f"{pad.name} {uur:02}:{minuut:02} {taken}"
                )

    def test_herhaaltaken_elk_op_een_eigen_minuut(self) -> None:
        for pad in CRONTABS:
            bezet: dict[int, str] = {}
            for regel in pad.read_text().splitlines():
                if not regel.strip() or regel.startswith(("#", "TZ=")):
                    continue
                minuut, uur = regel.split()[:2]
                if uur != "*":
                    continue
                for m in _veld(minuut, 0, 59):
                    self.assertNotIn(m, bezet, f"{pad.name}: :{m:02} ook {bezet.get(m)}")
                    bezet[m] = regel
                # Geen herhaaltaak op het hele of halve uur: daar staan de dagtaken.
                self.assertFalse(_veld(minuut, 0, 59) & {0, 30}, regel)

    @alleen_intern
    def test_geldtaken_houden_hun_tijd(self) -> None:
        crontab = (ROOT / "scripts" / "crontab").read_text()
        self.assertIn("\n5 6 * * * /app/scripts/run_cron_command.sh generate_invoices ", crontab)
        self.assertIn(
            "\n35 6 * * * /app/scripts/run_cron_command.sh controleer_factuurrun ", crontab
        )

    @alleen_intern
    def test_backup_vroeg_in_het_halfuur_voor_de_media_backup(self) -> None:
        # backup_db.sh maakt de media-backup alleen als de dump vóór 03:30 klaar is.
        regel = next(
            r
            for r in (ROOT / "scripts" / "crontab").read_text().splitlines()
            if "backup_db.sh" in r and not r.startswith("#")
        )
        minuten = _veld(regel.split()[0], 0, 59)
        self.assertEqual(len(minuten), 2)
        self.assertLess(min(minuten), 10)
