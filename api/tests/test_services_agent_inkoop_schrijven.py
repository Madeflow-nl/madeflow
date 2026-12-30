"""Inkoop-schrijfservice: herlezen, annuleren, bon aanbieden; logboek en tenant (ADR-0019 Regel 8)."""

from __future__ import annotations

import tempfile
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from api.models import AgentLogboek, AgentScope
from api.services.agent_inkoop_schrijven import (
    InkoopFout,
    bon_aanbieden,
    levering_annuleren,
    levering_bevestigen,
    levering_handmatig,
    levering_herlezen,
    regel_koppelen,
)
from api.services.agent_token import geef_uit
from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus
from sourcing.services.levering_handmatig import HandmatigeRegel

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
KICK = "api.services.agent_inkoop_schrijven.kick_parse_pakbon"


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class InkoopSchrijvenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.token = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Inkoop Mac",
            scopes=[AgentScope.INKOOP_LEZEN.value, AgentScope.INKOOP_SCHRIJVEN.value],
            dagen=30,
        ).token
        self.levering = Levering.objects.create(tenant=self.tenant, foto="pakbonnen/x.pdf")

    def _logboek(self) -> list[tuple[str, str]]:
        return list(AgentLogboek.objects.order_by("volgnummer").values_list("tool", "uitkomst"))

    def test_bon_aanbieden_maakt_concept_en_logt_zonder_bestandsnaam(self) -> None:
        bestand = SimpleUploadedFile("../../etc/<script>.pdf", PDF, content_type="application/pdf")

        with patch("sourcing.services.bon_aanbieden.kick_parse_pakbon"):
            levering = bon_aanbieden(self.token, bestand)

        self.assertEqual(levering.status, LeveringStatus.CONCEPT)
        self.assertNotIn("script", levering.foto.name)
        regel = AgentLogboek.objects.get(tool="bon_aanbieden")
        self.assertEqual((regel.domein, regel.object_id), ("inkoop", str(levering.pk)))
        self.assertNotIn("script", str(regel.na))

    def test_herlezen_start_de_worker_en_logt(self) -> None:
        with patch(KICK) as kick:
            levering_herlezen(self.token, self.levering.pk)

        kick.assert_called_once_with(self.levering.pk)
        self.assertEqual(self._logboek(), [("levering_herlezen", "gelukt")])
        audit = ActivityLog.objects.get(action="levering_opnieuw_gelezen")
        self.assertEqual(audit.changes["via"]["new"], "agent Inkoop Mac")

    def test_annuleren_van_bevestigde_levering_weigert_en_logt(self) -> None:
        Levering.objects.filter(pk=self.levering.pk).update(status=LeveringStatus.BEVESTIGD)

        with self.assertRaises(InkoopFout) as ctx:
            levering_annuleren(self.token, self.levering.pk)

        self.assertEqual(ctx.exception.status, 409)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)
        self.assertEqual(self._logboek(), [("levering_annuleren", "geweigerd")])

    def test_annuleren_van_concept_lukt(self) -> None:
        levering_annuleren(self.token, self.levering.pk)

        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.GEANNULEERD)

    def test_herlezen_van_bevestigde_levering_weigert(self) -> None:
        Levering.objects.filter(pk=self.levering.pk).update(status=LeveringStatus.BEVESTIGD)

        with patch(KICK) as kick, self.assertRaises(InkoopFout):
            levering_herlezen(self.token, self.levering.pk)

        kick.assert_not_called()

    def test_levering_van_andere_tenant_is_404_zonder_logregel(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-inkoop-schrijf")
        vreemd = Levering.objects.create(tenant=ander)

        with self.assertRaises(InkoopFout) as ctx:
            levering_annuleren(self.token, vreemd.pk)

        self.assertEqual(ctx.exception.status, 404)
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.status, LeveringStatus.CONCEPT)
        self.assertEqual(self._logboek(), [])

    def test_koppelen_aan_inactief_ingredient_weigert_en_logt(self) -> None:
        oud = Ingredient.objects.create(tenant=self.tenant, name="Oud meel", is_active=False)
        regel = Leveringsregel.objects.create(
            levering=self.levering, ruwe_naam="Meel", hoeveelheid=Decimal("2"), eenheid="zak"
        )

        with self.assertRaises(InkoopFout) as ctx:
            regel_koppelen(
                self.token,
                self.levering.pk,
                regel.pk,
                ingredient_id=oud.pk,
                inhoud_per_stuk=None,
                inhoud_eenheid="",
                stuks_per_colli=None,
            )

        self.assertEqual(ctx.exception.status, 400)
        regel.refresh_from_db()
        self.assertIsNone(regel.ingredient_id)
        self.assertEqual(self._logboek(), [("regel_koppelen", "geweigerd")])

    def test_handmatig_bij_onbekende_leverancier_maakt_niets(self) -> None:
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem")

        with self.assertRaises(InkoopFout):
            levering_handmatig(
                self.token,
                leverancier="Nieuwe molen",
                leveringsdatum=date(2026, 11, 20),
                regels=[
                    HandmatigeRegel(
                        ingredient_id=bloem.pk, hoeveelheid=Decimal("250"), eenheid="kg"
                    )
                ],
            )

        self.assertEqual(Levering.objects.count(), 1)
        self.assertEqual(self._logboek(), [("levering_handmatig", "geweigerd")])

    def test_bevestigen_zonder_verwacht_netto_weigert(self) -> None:
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem")
        Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Bloem",
            ingredient=bloem,
            hoeveelheid=Decimal("250"),
            eenheid="kg",
        )

        with self.assertRaises(InkoopFout) as ctx:
            levering_bevestigen(self.token, self.levering.pk, {})

        self.assertIn("Bloem: geef het verwachte netto mee.", ctx.exception.redenen)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.CONCEPT)

    def test_bevestigen_tijdens_herlezen_weigert_op_grens_1(self) -> None:
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem")
        regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Bloem",
            ingredient=bloem,
            hoeveelheid=Decimal("250"),
            eenheid="kg",
        )
        Levering.objects.filter(pk=self.levering.pk).update(controle_status="rond")
        with patch(KICK):
            levering_herlezen(self.token, self.levering.pk)

        with self.assertRaises(InkoopFout) as ctx:
            levering_bevestigen(self.token, self.levering.pk, {regel.pk: Decimal("250000")})

        self.assertIn("rekent niet rond", " ".join(ctx.exception.redenen))
