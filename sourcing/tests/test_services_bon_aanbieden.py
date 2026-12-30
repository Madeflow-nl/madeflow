"""Tests voor ``bied_bon_aan``: concept-levering, worker-start, vangnet op het bestand, tenant."""

from __future__ import annotations

import tempfile
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from sourcing.models import Levering, LeveringStatus
from sourcing.services.bon_aanbieden import bied_bon_aan, kick_parse_pakbon, kick_worker

# Kleinste geldige PDF-kop: de magic-byte-check kijkt naar het begin van het bestand.
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
KICK = "sourcing.services.bon_aanbieden.kick_parse_pakbon"


def _pdf(naam: str = "bon.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(naam, PDF, content_type="application/pdf")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class BiedBonAanTests(MadeFlowTestCase):
    def test_pdf_geeft_concept_levering_en_start_lezen(self) -> None:
        with patch(KICK) as kick:
            levering = bied_bon_aan(self.tenant, _pdf(), actor=self.user)

        self.assertEqual(levering.tenant, self.tenant)
        self.assertEqual(levering.status, LeveringStatus.CONCEPT)
        self.assertTrue(levering.foto)
        kick.assert_called_once_with(levering.pk)
        log = ActivityLog.objects.get(action="pakbon_geupload", target_id=levering.pk)
        self.assertFalse(log.changes)

    def test_via_agent_staat_in_het_log(self) -> None:
        with patch(KICK):
            levering = bied_bon_aan(self.tenant, _pdf(), actor=None, via="agent")

        log = ActivityLog.objects.get(action="pakbon_geupload", target_id=levering.pk)
        self.assertEqual(log.changes["via"]["new"], "agent")

    def test_geen_pdf_of_foto_maakt_niets(self) -> None:
        nep = SimpleUploadedFile(
            "bon.pdf", b"#!/bin/sh\necho hoi\n", content_type="application/pdf"
        )

        with patch(KICK) as kick, self.assertRaises(ValidationError):
            bied_bon_aan(self.tenant, nep, actor=self.user)

        self.assertEqual(Levering.objects.count(), 0)
        kick.assert_not_called()

    def test_levering_hoort_bij_de_meegegeven_tenant(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-bon")

        with patch(KICK):
            levering = bied_bon_aan(ander, _pdf(), actor=None)

        self.assertEqual(Levering.objects.for_tenant(ander).get().pk, levering.pk)
        self.assertFalse(Levering.objects.for_tenant(self.tenant).exists())

    def test_kick_start_de_parse_pakbon_worker(self) -> None:
        with patch("sourcing.services.bon_aanbieden.subprocess.Popen") as popen:
            kick_parse_pakbon(42)

            kick_worker("parse_factuur", 7)

        self.assertEqual(popen.call_args_list[0].args[0][-2:], ["parse_pakbon", "42"])
        self.assertEqual(popen.call_args_list[1].args[0][-2:], ["parse_factuur", "7"])
