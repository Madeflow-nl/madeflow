"""Beveiligd agent-logboek: hashketen, privacy, tenantscheiding en alleen-toevoegen (ADR-0019)."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import skipUnless

from django.db import DatabaseError, connection, connections, transaction
from django.test import TransactionTestCase

from api.models import AgentLogboek, AgentLogboekIP
from api.services import agent_logboek
from api.services.agent_logboek import LogboekFout, Regel, controleer_keten, schrijf
from core.models import Tenant
from core.services.db_rol import app_rol_inrichten
from core.test_base import MadeFlowTestCase


def _regel(**extra: object) -> Regel:
    basis: dict[str, object] = {
        "tool": "recept_wijzigen",
        "domein": "recepten",
        "uitkomst": AgentLogboek.Uitkomst.GELUKT,
        "sleutel_id": 7,
        "sleutel_label": "Claude op laptop",
        "object_type": "recipe",
        "object_id": "12",
        "voor": {"zout_g": 18},
        "na": {"zout_g": 22},
    }
    basis.update(extra)
    return Regel(**basis)  # type: ignore[arg-type]


class AgentLogboekKetenTests(MadeFlowTestCase):
    def test_eerste_regel_heeft_volgnummer_1_en_lege_vorige_hash(self) -> None:
        regel = schrijf(self.tenant, _regel())
        self.assertEqual(regel.volgnummer, 1)
        self.assertEqual(regel.vorige_hash, "")
        self.assertEqual(regel.hash, agent_logboek.bereken_hash(regel))

    def test_keten_sluit_aan_en_controle_is_schoon(self) -> None:
        eerste = schrijf(self.tenant, _regel())
        tweede = schrijf(self.tenant, _regel(na={"zout_g": 20}))
        self.assertEqual(tweede.volgnummer, 2)
        self.assertEqual(tweede.vorige_hash, eerste.hash)
        self.assertIsNone(controleer_keten(self.tenant))

    def test_hash_na_opnieuw_lezen_uit_de_database_klopt(self) -> None:
        schrijf(self.tenant, _regel(voor={"b": 1, "a": [1, 2]}, na={"a": "x"}))
        regel = AgentLogboek.objects.get(tenant=self.tenant)
        self.assertEqual(agent_logboek.bereken_hash(regel), regel.hash)

    def test_gemanipuleerde_inhoud_wordt_gevonden(self) -> None:
        schrijf(self.tenant, _regel())
        schrijf(self.tenant, _regel())
        schrijf(self.tenant, _regel())
        regel = AgentLogboek.objects.get(tenant=self.tenant, volgnummer=2)
        regel.na = {"zout_g": 99}
        self.assertNotEqual(agent_logboek.bereken_hash(regel), regel.hash)
        if connection.vendor != "postgresql":
            # Op SQLite geen trigger: manipuleer in de database zelf. Op PostgreSQL bewijst
            # AgentLogboekPostgresTests dit met de trigger tijdelijk uit (als eigenaar).
            AgentLogboek.objects.filter(pk=regel.pk).update(na={"zout_g": 99})
            self.assertEqual(controleer_keten(self.tenant), 2)

    def test_weggehaalde_regel_geeft_gat(self) -> None:
        if connection.vendor == "postgresql":
            self.skipTest("Op PostgreSQL weigert de trigger het weghalen; zie de rechten-tests.")
        for _ in range(3):
            schrijf(self.tenant, _regel())
        AgentLogboek.objects.filter(tenant=self.tenant, volgnummer=2).delete()
        self.assertEqual(controleer_keten(self.tenant), 2)

    def test_elke_tenant_heeft_een_eigen_keten(self) -> None:
        ander = Tenant.objects.create(name="Andere bakker", slug="andere-bakker-lb")
        schrijf(self.tenant, _regel())
        regel_b = schrijf(ander, _regel())
        self.assertEqual(regel_b.volgnummer, 1)
        self.assertEqual(AgentLogboek.objects.for_tenant(self.tenant).count(), 1)
        self.assertIsNone(controleer_keten(ander))

    def test_ip_staat_apart_en_als_hash_in_het_logboek(self) -> None:
        regel = schrijf(self.tenant, _regel(ip="203.0.113.9"))
        self.assertNotIn("203.0.113.9", regel.ip_hash)
        self.assertEqual(len(regel.ip_hash), 64)
        self.assertTrue(
            AgentLogboekIP.objects.filter(
                tenant=self.tenant, logboek_volgnummer=regel.volgnummer, ip="203.0.113.9"
            ).exists()
        )

    def test_laatste_geeft_volgnummer_en_hash(self) -> None:
        self.assertEqual(agent_logboek.laatste(self.tenant), (0, ""))
        regel = schrijf(self.tenant, _regel())
        self.assertEqual(agent_logboek.laatste(self.tenant), (1, regel.hash))


class AgentLogboekPrivacyTests(MadeFlowTestCase):
    def test_persoons_en_geheime_velden_worden_geweigerd(self) -> None:
        for veld in ("email", "Telefoon", "wachtwoord", "token", "iban", "totp"):
            with self.subTest(veld=veld), self.assertRaises(LogboekFout):
                schrijf(self.tenant, _regel(na={veld: "x"}))
        self.assertFalse(AgentLogboek.objects.exists())

    def test_mailadres_in_een_waarde_wordt_geweigerd_ook_genest(self) -> None:
        with self.assertRaises(LogboekFout):
            schrijf(self.tenant, _regel(voor={"notitie": ["bel klant", "jan@voorbeeld.nl"]}))

    def test_gewone_receptvelden_mogen(self) -> None:
        regel = schrijf(self.tenant, _regel(na={"allergenen": ["gluten"], "naam": "Rozijnenbrood"}))
        self.assertEqual(regel.na, {"allergenen": ["gluten"], "naam": "Rozijnenbrood"})


@skipUnless(connection.vendor == "postgresql", "Rechten en advisory locks vereisen PostgreSQL")
class AgentLogboekPostgresTests(TransactionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(name="Logboekbakker", slug="logboekbakker")
        self.rol = f"test_app_{uuid.uuid4().hex[:10]}"

    def tearDown(self) -> None:
        with connection.cursor() as cursor:
            cursor.execute("RESET ROLE")
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [self.rol])
            if cursor.fetchone():
                cursor.execute(f'DROP OWNED BY "{self.rol}"')
                cursor.execute(f'DROP ROLE "{self.rol}"')
        super().tearDown()

    def _als_app(self, opdracht: str) -> None:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SET LOCAL ROLE "{self.rol}"')
            cursor.execute(opdracht)

    def test_trigger_weigert_wijzigen_en_weghalen_ook_voor_de_eigenaar(self) -> None:
        schrijf(self.tenant, _regel())
        for poging in (
            lambda: AgentLogboek.objects.filter(tenant=self.tenant).update(tool="anders"),
            lambda: AgentLogboek.objects.filter(tenant=self.tenant).delete(),
        ):
            with self.assertRaises(DatabaseError), transaction.atomic():
                poging()
        self.assertEqual(AgentLogboek.objects.get(tenant=self.tenant).tool, "recept_wijzigen")

    def test_app_rol_mag_toevoegen_maar_niet_wijzigen_legen_of_trigger_weghalen(self) -> None:
        with transaction.atomic(), connection.cursor() as cursor:
            app_rol_inrichten(cursor, self.rol, None)
        schrijf(self.tenant, _regel())
        self._als_app("SELECT count(*) FROM api_agentlogboek")
        for opdracht in (
            "UPDATE api_agentlogboek SET tool = 'x'",
            "DELETE FROM api_agentlogboek",
            "TRUNCATE api_agentlogboek",
            "DROP TRIGGER api_agentlogboek_geen_wijziging ON api_agentlogboek",
            "ALTER TABLE api_agentlogboek DISABLE TRIGGER ALL",
        ):
            with self.subTest(opdracht=opdracht), self.assertRaises(DatabaseError):
                self._als_app(opdracht)

    def test_app_rol_kan_via_de_service_schrijven(self) -> None:
        with transaction.atomic(), connection.cursor() as cursor:
            app_rol_inrichten(cursor, self.rol, None)
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(f'SET LOCAL ROLE "{self.rol}"')
            schrijf(self.tenant, _regel(ip="198.51.100.4"))
        self.assertEqual(AgentLogboek.objects.filter(tenant=self.tenant).count(), 1)

    def test_eigenaar_die_de_trigger_omzeilt_breekt_de_keten(self) -> None:
        for _ in range(3):
            schrijf(self.tenant, _regel())
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE api_agentlogboek DISABLE TRIGGER USER")
            try:
                cursor.execute(
                    "UPDATE api_agentlogboek SET na = '{\"zout_g\": 99}' "
                    "WHERE tenant_id = %s AND volgnummer = 2",
                    [self.tenant.pk],
                )
            finally:
                cursor.execute("ALTER TABLE api_agentlogboek ENABLE TRIGGER USER")
        self.assertEqual(controleer_keten(self.tenant), 2)

    def test_parallel_schrijven_geeft_geen_gaten_of_dubbelen(self) -> None:
        def werk(_: int) -> int:
            try:
                return schrijf(self.tenant, _regel()).volgnummer
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=6) as pool:
            nummers = sorted(pool.map(werk, range(18)))
        self.assertEqual(nummers, list(range(1, 19)))
        self.assertIsNone(controleer_keten(self.tenant))


class ControleerPrivacyTests(MadeFlowTestCase):
    def test_publieke_check_weigert_vooraf(self) -> None:
        agent_logboek.controleer_privacy({"naam": "Rozijnenbrood"})
        with self.assertRaises(LogboekFout):
            agent_logboek.controleer_privacy({"tekst": "schrijf naar a@b.nl"})
