"""Guard: de pg-client in de Docker-image MOET dezelfde major hebben als de
Postgres-server in de compose-files.

Achtergrond: een dump gemaakt met een nieuwere ``pg_dump`` dan de restore-server
laat zich niet schoon terugzetten (pg17-dump bevat ``SET transaction_timeout``
dat pg16 weigert onder ``ON_ERROR_STOP=1``). Dat maakte prod-backups stilletjes
niet-restorebaar tot het in de restore-drill van 2026-06-13 boven kwam. Deze
statische guard vangt elke toekomstige scheefstand (base-image-bump die de
client-major verschuift, of een ``postgres:N``-bump zonder de client mee te
trekken) bij CI, niet pas tijdens een noodherstel.

Bewust ``SimpleTestCase`` (geen DB): de test leest alleen ``Dockerfile`` en de
compose-files. Zie ``docs/runbooks/backup-restore.md`` en het geheugen
``project_backup_pgclient_server_skew``.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.test import SimpleTestCase

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = PROJECT_ROOT / "Dockerfile"
COMPOSE_FILES = (
    "docker-compose.yml",
    "docker-compose.prod.yml",
    "docker-compose.staging.yml",
)


def _client_major_from_dockerfile() -> int:
    """De expliciet gepinde ``postgresql-client-<major>`` uit de Dockerfile."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    majors = {int(m) for m in re.findall(r"postgresql-client-(\d+)\b", text)}
    if not majors:
        raise AssertionError(
            "Geen 'postgresql-client-<major>' in Dockerfile. De kale "
            "'postgresql-client' meta-pkg is verboden: pin de client expliciet op "
            "de Postgres-server-major. Zie docs/runbooks/backup-restore.md."
        )
    if len(majors) > 1:
        raise AssertionError(
            f"Inconsistente postgresql-client-majors in Dockerfile: {sorted(majors)}. "
            "Pin overal dezelfde major."
        )
    return majors.pop()


def _server_majors_from_compose() -> dict[str, int]:
    """De ``postgres:<major>`` server-image per compose-file dat bestaat."""
    majors: dict[str, int] = {}
    for name in COMPOSE_FILES:
        path = PROJECT_ROOT / name
        if not path.exists():
            continue
        match = re.search(r"image:\s*postgres:(\d+)", path.read_text(encoding="utf-8"))
        if match:
            majors[name] = int(match.group(1))
    return majors


class PgClientServerParityTests(SimpleTestCase):
    """pg_dump-client-major == Postgres-server-major, anders is een backup niet restorebaar."""

    def test_client_matches_every_compose_server(self) -> None:
        client = _client_major_from_dockerfile()
        servers = _server_majors_from_compose()
        self.assertTrue(servers, "Geen 'image: postgres:<major>' in de compose-files gevonden.")
        mismatches = {name: major for name, major in servers.items() if major != client}
        self.assertFalse(
            mismatches,
            f"pg-client (Dockerfile) = {client}, maar Postgres-server = {mismatches}. "
            "Een dump van een nieuwere pg_dump laat zich niet schoon terugzetten in een "
            "oudere server. Houd 'postgresql-client-N' (Dockerfile) gelijk aan "
            "'postgres:N' (compose). Zie docs/runbooks/backup-restore.md.",
        )
