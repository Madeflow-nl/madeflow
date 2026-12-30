"""Anker, nachtelijke controle, alarm en pauze van het agent-logboek (ADR-0019 Regel 6)."""

from __future__ import annotations

from datetime import date
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import override_settings

from api.models import AgentInstelling, AgentLogboek, AgentLogboekAnker, AgentScope
from api.services import agent_anker, agent_terugzetten
from api.services.agent_logboek import Regel, schrijf
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase


def _actie() -> Regel:
    return Regel(tool="recept_wijzigen", domein="recepten", uitkomst="gelukt", na={"zout_g": 22})


class AgentAnkerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.agent_api_actief = True
        self.tenant.save()
        AgentInstelling.objects.create(tenant=self.tenant, anker_ontvanger="anker@voorbeeld.test")
        mail.outbox.clear()

    def test_anker_legt_laatste_regel_vast_en_mailt_alleen_de_ontvanger(self) -> None:
        schrijf(self.tenant, _actie())
        anker = agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        self.assertEqual(anker.volgnummer, 2)  # de anker-regel zelf hoort erbij
        laatste = AgentLogboek.objects.get(tenant=self.tenant, volgnummer=2)
        self.assertEqual((laatste.tool, anker.hash), ("anker", laatste.hash))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["anker@voorbeeld.test"])
        self.assertIn(anker.hash, str(mail.outbox[0].message()))

    def test_anker_is_idempotent_per_dag_ook_zonder_acties(self) -> None:
        eerste = agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        tweede = agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        self.assertEqual(eerste.pk, tweede.pk)
        derde = agent_anker.maak_anker(self.tenant, date(2026, 11, 23))
        self.assertEqual(derde.volgnummer, eerste.volgnummer + 1)

    def test_lege_ontvanger_geeft_geen_anker_mail(self) -> None:
        AgentInstelling.objects.filter(tenant=self.tenant).update(anker_ontvanger="")
        agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        self.assertEqual(mail.outbox, [])

    @override_settings(PLATFORM_DIGEST_EMAIL="Anker@Voorbeeld.test")
    def test_ontvanger_gelijk_aan_digest_krijgt_toch_de_losse_mail(self) -> None:
        """Een eigen installatie draait geen digest; het getal mag nooit stil wegvallen."""
        agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        self.assertEqual(len(mail.outbox), 1)

    def test_ankers_voor_digest_toont_anker_en_ontbrekend(self) -> None:
        ander = Tenant.objects.create(
            name="Zonder anker", slug="zonder-anker", agent_api_actief=True
        )
        anker = agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        rijen = {r.tenant_naam: r for r in agent_anker.ankers_voor_digest(date(2026, 11, 22))}
        eigen = rijen[self.tenant.name]
        self.assertEqual(
            (eigen.volgnummer, eigen.hash, eigen.ontbreekt), (anker.volgnummer, anker.hash, False)
        )
        self.assertTrue(rijen[ander.name].ontbreekt)
        self.assertEqual(agent_anker.ankers_voor_digest(date(2026, 11, 23))[0].volgnummer, None)

    def test_gave_keten_geeft_geen_alarm(self) -> None:
        schrijf(self.tenant, _actie())
        agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        mail.outbox.clear()
        self.assertTrue(agent_anker.controleer(self.tenant).gaaf)
        self.assertEqual(mail.outbox, [])

    def test_breuk_geeft_alarm_en_pauzeert_sleutels_van_alleen_deze_tenant(self) -> None:
        if connection.vendor == "postgresql":
            self.skipTest("Op PostgreSQL weigert de trigger de manipulatie (zie logboek-tests).")
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        sleutel = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        ).token
        ander = Tenant.objects.create(name="Andere", slug="andere-anker", agent_api_actief=True)
        schrijf(self.tenant, _actie())
        agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        AgentLogboek.objects.filter(tenant=self.tenant, volgnummer=1).update(na={"zout_g": 99})
        mail.outbox.clear()

        uitkomst = agent_anker.controleer(self.tenant)

        self.assertEqual(uitkomst.breuk_bij, 1)
        sleutel.refresh_from_db()
        self.assertIsNotNone(sleutel.gepauzeerd_op)
        self.assertFalse(sleutel.is_bruikbaar(sleutel.created_at))
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(mail.outbox[0].subject.startswith("[MadeFlow-alarm]"))
        self.assertTrue(agent_anker.controleer(ander).gaaf)

    def _gebroken_keten(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        schrijf(self.tenant, _actie())
        schrijf(self.tenant, _actie())
        AgentLogboek.objects.filter(tenant=self.tenant, volgnummer=1).update(na={"zout_g": 99})

    def test_na_vrijgeven_geeft_dezelfde_breuk_geen_nieuwe_pauze(self) -> None:
        if connection.vendor == "postgresql":
            self.skipTest("Op PostgreSQL weigert de trigger de manipulatie.")
        self._gebroken_keten()
        self.assertEqual(agent_anker.eerste_breuk(self.tenant), 1)
        agent_anker.controleer(self.tenant)
        agent_terugzetten.geef_vrij(self.tenant, self.user)
        mail.outbox.clear()

        uitkomst = agent_anker.controleer(self.tenant)

        self.assertTrue(uitkomst.gaaf)
        self.assertEqual(mail.outbox, [])

    def test_nieuwe_breuk_na_vrijgeven_geeft_wel_alarm(self) -> None:
        if connection.vendor == "postgresql":
            self.skipTest("Op PostgreSQL weigert de trigger de manipulatie.")
        self._gebroken_keten()
        agent_terugzetten.geef_vrij(self.tenant, self.user)
        regel = schrijf(self.tenant, _actie())
        AgentLogboek.objects.filter(pk=regel.pk).update(na={"zout_g": 1})
        mail.outbox.clear()

        uitkomst = agent_anker.controleer(self.tenant)

        self.assertEqual(uitkomst.breuk_bij, regel.volgnummer)
        self.assertEqual(len(mail.outbox), 1)

    def test_herschreven_keten_valt_door_de_mand_tegen_het_anker(self) -> None:
        if connection.vendor == "postgresql":
            self.skipTest("Op PostgreSQL weigert de trigger de manipulatie.")
        schrijf(self.tenant, _actie())
        anker = agent_anker.maak_anker(self.tenant, date(2026, 11, 22))
        # Iemand herschrijft de keten consistent, maar het anker kent de oude hash.
        AgentLogboek.objects.filter(tenant=self.tenant).delete()
        schrijf(self.tenant, _actie())
        schrijf(self.tenant, _actie())
        self.assertEqual(agent_anker.controleer(self.tenant).breuk_bij, anker.volgnummer)

    def test_commands_draaien_voor_betrokken_tenants(self) -> None:
        call_command("agent_logboek_anker", stdout=StringIO())
        self.assertTrue(AgentLogboekAnker.objects.filter(tenant=self.tenant).exists())
        uit = StringIO()
        call_command("agent_logboek_controleer", stdout=uit)
        self.assertIn("logboek gaaf", uit.getvalue())

    def test_controleer_command_faalt_bij_breuk(self) -> None:
        if connection.vendor == "postgresql":
            self.skipTest("Op PostgreSQL weigert de trigger de manipulatie.")
        schrijf(self.tenant, _actie())
        AgentLogboek.objects.filter(tenant=self.tenant).update(tool="anders")
        with self.assertRaises(CommandError):
            call_command("agent_logboek_controleer", stdout=StringIO())
