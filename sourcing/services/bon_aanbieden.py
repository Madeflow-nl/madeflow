"""Een bon aanbieden: concept-levering maken met het bestand als bewijs en de lees-worker starten.

Eén pad voor het reviewscherm en (later) de agent-ingang (vondst V-I3 in
``docs/plans/PLAN_AGENT_INKOOP.md``). De buitendeur blijft ``PakbonUploadSerializer`` (25 MB,
foto of PDF); deze service toetst de bestandsinhoud nog eens als vangnet (ADR-0002 regel 2),
omdat ``Levering.objects.create`` de veldvalidators niet draait. De inkoopfactuur
(``factuur_upload``) blijft hier bewust buiten (V-I4).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.http import HttpRequest

from core.services.activity_log import log_activity
from core.validators import validate_pakbon_upload
from sourcing.models import Levering

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant


def kick_worker(command: str, object_id: int) -> None:
    """Start een lees-worker in een los proces (detached, geen thread/timeout)."""
    subprocess.Popen(  # noqa: S603 - vaste argv, geen shell, geen user-input in het pad
        [
            sys.executable,
            str(Path(settings.BASE_DIR) / "manage.py"),
            command,
            str(object_id),
        ],
        cwd=str(settings.BASE_DIR),
    )


def kick_parse_pakbon(levering_id: int) -> None:
    """Start de parse_pakbon-worker voor deze levering."""
    kick_worker("parse_pakbon", levering_id)


def bied_bon_aan(
    tenant: Tenant,
    bestand: Any,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    via: str = "scherm",
    request: HttpRequest | None = None,
) -> Levering:
    """Maak een concept-levering van deze bon, start het lezen en log de upload.

    ``bestand`` is een al door de serializer gecontroleerd uploadbestand; een bestand dat geen
    foto of PDF is, geeft hier alsnog een ``ValidationError`` en er ontstaat niets. ``via``
    komt in het activiteitenlog als het niet het scherm is (bijvoorbeeld ``agent``).
    """
    validate_pakbon_upload(bestand)
    levering = Levering.objects.create(tenant=tenant, foto=bestand)
    kick_parse_pakbon(levering.pk)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="pakbon_geupload",
        target_type="levering",
        target_id=levering.pk,
        target_label=f"Levering {levering.pk}",
        changes={"via": {"old": "", "new": via}} if via != "scherm" else None,
        request=request,
    )
    return levering
