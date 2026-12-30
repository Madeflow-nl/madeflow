"""Tests voor de schijfruimte-meting in de digest.

Borgt de drempels, de bytes-parsing van ``df -k``, en vooral dat elke storing
ONMEETBAAR oplevert in plaats van een stilte of een verzonnen getal. Dat laatste
is de hele reden dat deze module bestaat: de oude ``disk-alert.sh`` op prod viel
stil na de SOPS-migratie en niemand zag het, terwijl de schijf naar 85% liep.

Geen netwerk: de SSH-call is overal gemockt.
"""

from __future__ import annotations

import os
import subprocess
from unittest.mock import patch

from django.test import SimpleTestCase

from core.services.monitoring.disk_usage import (
    STATE_KRAP,
    STATE_KRITIEK,
    STATE_OK,
    STATE_ONMEETBAAR,
    DiskUsage,
    build_disk_usage,
    check_server_disk,
    check_storagebox_disk,
)

_RUN = "core.services.monitoring.disk_usage.subprocess.run"
_KEY_EXISTS = "core.services.monitoring.disk_usage.os.path.exists"
_DISK_USAGE = "core.services.monitoring.disk_usage.shutil.disk_usage"

_DOEL = {"HETZNER_STORAGE_USER": "u000000", "HETZNER_STORAGE_HOST": "backup.example"}

# Uitvoer van een backupserver (1 TB, 8,4 GB gebruikt), met fictieve gebruiker.
_DF_OUTPUT = (
    "Filesystem           1K-blocks      Used Available Use% Mounted on\n"
    "u000000             1073741824   8808038 1064933786   1% /home\n"
)


class DrempelsTest(SimpleTestCase):
    """De vertaling van percentage naar state."""

    def test_onder_tachtig_procent_is_ok_en_geen_alarm(self) -> None:
        row = DiskUsage(
            label="Server",
            state=STATE_OK,
            used_bytes=47,
            total_bytes=100,
            avail_bytes=53,
        )
        self.assertEqual(row.pct, 47)
        self.assertFalse(row.is_alert)

    def test_tachtig_procent_is_krap(self) -> None:
        with patch(_DISK_USAGE) as mock:
            mock.return_value = type("U", (), {"used": 80, "total": 100, "free": 20})()
            row = check_server_disk()
        self.assertEqual(row.state, STATE_KRAP)
        self.assertTrue(row.is_alert)

    def test_negentig_procent_is_kritiek(self) -> None:
        with patch(_DISK_USAGE) as mock:
            mock.return_value = type("U", (), {"used": 91, "total": 100, "free": 9})()
            row = check_server_disk()
        self.assertEqual(row.state, STATE_KRITIEK)

    def test_onmeetbaar_telt_als_alarm_niet_als_geen_nieuws(self) -> None:
        """Een mislukte meting is een bewakingsgat, geen groen vinkje."""
        row = DiskUsage(label="Server", state=STATE_ONMEETBAAR)
        self.assertTrue(row.is_alert)
        self.assertEqual(row.pct, 0)


class ServerMetingTest(SimpleTestCase):
    def test_leest_de_hostschijf_en_toont_mensregel(self) -> None:
        with patch(_DISK_USAGE) as mock:
            mock.return_value = type(
                "U", (), {"used": 34 * 1024**3, "total": 75 * 1024**3, "free": 41 * 1024**3}
            )()
            row = check_server_disk()
        self.assertEqual(row.label, "Server")
        self.assertEqual(row.state, STATE_OK)
        self.assertEqual(row.pct, 46)
        self.assertEqual(row.detail, "34,0 GB van 75,0 GB")

    def test_oserror_wordt_onmeetbaar_met_reden(self) -> None:
        with patch(_DISK_USAGE, side_effect=OSError("geen toegang")):
            row = check_server_disk()
        self.assertEqual(row.state, STATE_ONMEETBAAR)
        self.assertIn("geen toegang", row.detail)


class StorageBoxZonderDoelTest(SimpleTestCase):
    """Geen gebruiker of host in de omgeving: zichtbaar onmeetbaar, zonder SSH-poging."""

    def test_zonder_gebruiker_en_host_onmeetbaar_zonder_ssh(self) -> None:
        clean = {k: v for k, v in os.environ.items() if not k.startswith("HETZNER_STORAGE_")}
        with (
            patch.dict(os.environ, clean, clear=True),
            patch(_KEY_EXISTS, return_value=True),
            patch(_RUN) as run,
        ):
            row = check_storagebox_disk()
        self.assertEqual(row.state, STATE_ONMEETBAAR)
        self.assertIn("HETZNER_STORAGE_USER", row.detail)
        run.assert_not_called()

    def test_alleen_gebruiker_is_niet_genoeg(self) -> None:
        clean = {k: v for k, v in os.environ.items() if not k.startswith("HETZNER_STORAGE_")}
        clean["HETZNER_STORAGE_USER"] = "u000000"
        with (
            patch.dict(os.environ, clean, clear=True),
            patch(_KEY_EXISTS, return_value=True),
            patch(_RUN) as run,
        ):
            row = check_storagebox_disk()
        self.assertEqual(row.state, STATE_ONMEETBAAR)
        run.assert_not_called()

    def test_doel_uit_de_omgeving_staat_in_het_ssh_commando(self) -> None:
        with (
            patch.dict(os.environ, _DOEL),
            patch(_KEY_EXISTS, return_value=True),
            patch(_RUN) as run,
        ):
            run.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout=_DF_OUTPUT, stderr=""
            )
            check_storagebox_disk()
        self.assertIn("u000000@backup.example", run.call_args[0][0])


@patch.dict(os.environ, _DOEL)
class StorageBoxTest(SimpleTestCase):
    def test_parseert_df_uitvoer_naar_bytes(self) -> None:
        with patch(_KEY_EXISTS, return_value=True), patch(_RUN) as mock:
            mock.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout=_DF_OUTPUT, stderr=""
            )
            row = check_storagebox_disk()
        self.assertEqual(row.label, "Backupserver")
        self.assertEqual(row.state, STATE_OK)
        self.assertEqual(row.pct, 1)
        self.assertEqual(row.detail, "8,4 GB van 1,0 TB")

    def test_timeout_wordt_onmeetbaar(self) -> None:
        with (
            patch(_KEY_EXISTS, return_value=True),
            patch(_RUN, side_effect=subprocess.TimeoutExpired(cmd="ssh", timeout=20)),
        ):
            row = check_storagebox_disk()
        self.assertEqual(row.state, STATE_ONMEETBAAR)
        self.assertIn("geen antwoord", row.detail)

    def test_ssh_fout_wordt_onmeetbaar_met_stderr_regel(self) -> None:
        fout = subprocess.CalledProcessError(255, "ssh", stderr="Permission denied\n")
        with patch(_KEY_EXISTS, return_value=True), patch(_RUN, side_effect=fout):
            row = check_storagebox_disk()
        self.assertEqual(row.state, STATE_ONMEETBAAR)
        self.assertEqual(row.detail, "Permission denied")

    def test_onbekend_df_formaat_wordt_onmeetbaar_niet_nul(self) -> None:
        """Liever 'niet gemeten' dan een 0% dat als gezond leest."""
        with patch(_KEY_EXISTS, return_value=True), patch(_RUN) as mock:
            mock.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout="onzin\n", stderr=""
            )
            row = check_storagebox_disk()
        self.assertEqual(row.state, STATE_ONMEETBAAR)
        self.assertEqual(row.used_bytes, 0)

    def test_ssh_gebruikt_hostkey_pinning_en_batchmode(self) -> None:
        """Zelfde grendels als scripts/backup_db.sh: geen blinde host-key, geen prompt."""
        with patch(_KEY_EXISTS, return_value=True), patch(_RUN) as mock:
            mock.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout=_DF_OUTPUT, stderr=""
            )
            check_storagebox_disk()
        argv = mock.call_args[0][0]
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertIn("BatchMode=yes", argv)
        self.assertIn("df -k", argv)


@patch.dict(os.environ, _DOEL)
class BuildTest(SimpleTestCase):
    def test_levert_server_en_backupserver_in_die_volgorde(self) -> None:
        with (
            patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"}),
            patch(_KEY_EXISTS, return_value=True),
            patch(_DISK_USAGE) as disk,
            patch(_RUN) as run,
        ):
            disk.return_value = type("U", (), {"used": 1, "total": 100, "free": 99})()
            run.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout=_DF_OUTPUT, stderr=""
            )
            rows = build_disk_usage()
        self.assertEqual([r.label for r in rows], ["Server", "Backupserver"])

    def test_kapotte_storagebox_houdt_de_digest_niet_tegen(self) -> None:
        with (
            patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"}),
            patch(_KEY_EXISTS, return_value=True),
            patch(_DISK_USAGE) as disk,
            patch(_RUN, side_effect=OSError("weg")),
        ):
            disk.return_value = type("U", (), {"used": 1, "total": 100, "free": 99})()
            rows = build_disk_usage()
        self.assertEqual(rows[0].state, STATE_OK)
        self.assertEqual(rows[1].state, STATE_ONMEETBAAR)


@patch.dict(os.environ, _DOEL)
class SleutelOntbreektTest(SimpleTestCase):
    def test_zonder_ssh_sleutel_geen_netwerkpoging_maar_wel_onmeetbaar(self) -> None:
        """Geen sleutel = geen SSH-timeout, maar ook geen vals 'ok': zonder
        sleutel loopt de offsite-sync evenmin."""
        with patch(_KEY_EXISTS, return_value=False), patch(_RUN) as run:
            row = check_storagebox_disk()
        run.assert_not_called()
        self.assertEqual(row.state, STATE_ONMEETBAAR)
        self.assertIn("geen SSH-sleutel", row.detail)


@patch.dict(os.environ, _DOEL)
class DfParityTest(SimpleTestCase):
    """Het getoonde percentage moet gelijk zijn aan wat ``df -h`` op de machine zegt.

    Regressie van 2026-08-22: de eerste versie rekende used/total en toonde 38%
    waar df 41% gaf, want ext4 reserveert circa 5% voor root. Dat is de verkeerde
    kant op (alarm te laat) en het laat de mail de machine tegenspreken zodra
    iemand zelf gaat kijken. Cijfers hieronder komen van de feature-server.
    """

    def test_percentage_volgt_df_niet_used_gedeeld_door_total(self) -> None:
        with patch(_DISK_USAGE) as mock:
            mock.return_value = type(
                "U",
                (),
                {
                    "total": 105_089_261_568,
                    "used": 40_046_415_872,
                    "free": 59_657_359_360,
                },
            )()
            row = check_server_disk()
        self.assertEqual(row.pct, 41, "df -h gaf 41% op deze cijfers")
        self.assertEqual(row.detail, "37,3 GB van 97,9 GB")

    def test_storagebox_percentage_volgt_df(self) -> None:
        with patch(_KEY_EXISTS, return_value=True), patch(_RUN) as mock:
            mock.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout=_DF_OUTPUT, stderr=""
            )
            row = check_storagebox_disk()
        self.assertEqual(row.pct, 1, "df gaf 1% op deze cijfers")


class BackupserverAlleenOpProdTest(SimpleTestCase):
    """De Backupserver-regel hoort alleen op de machine die de offsite backups maakt.

    De feature-server draait dezelfde cron met een eigen PLATFORM_DIGEST_EMAIL, maar
    mag terecht niet bij de prod-Storage-Box. Zonder deze grens mailt hij elke nacht
    een rode "niet gemeten", en een alarm dat vaak onterecht afgaat leer je negeren.
    Gevonden bij de verificatie op de feature-server, 2026-08-22.
    """

    def test_zonder_vlag_alleen_de_server_regel(self) -> None:
        clean = {k: v for k, v in os.environ.items() if k != "BACKUP_MONITOR_ENABLED"}
        with (
            patch.dict(os.environ, clean, clear=True),
            patch(_DISK_USAGE) as disk,
            patch(_RUN) as run,
        ):
            disk.return_value = type("U", (), {"used": 1, "total": 100, "free": 99})()
            rows = build_disk_usage()
        run.assert_not_called()
        self.assertEqual([r.label for r in rows], ["Server"])

    def test_met_vlag_ook_de_backupserver(self) -> None:
        with (
            patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"}),
            patch(_KEY_EXISTS, return_value=True),
            patch(_DISK_USAGE) as disk,
            patch(_RUN) as run,
        ):
            disk.return_value = type("U", (), {"used": 1, "total": 100, "free": 99})()
            run.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout=_DF_OUTPUT, stderr=""
            )
            rows = build_disk_usage()
        self.assertEqual([r.label for r in rows], ["Server", "Backupserver"])
