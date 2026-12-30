"""TOTP-ontgrendeling en scope beheer (ADR-0019 Regel 3)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.test import APIClient

from api.authentication.agent_token import AgentPrincipal
from api.models import AgentLogboek, AgentOntgrendeling, AgentScope
from api.services import agent_actie, agent_ontgrendel
from api.services.agent_ontgrendel import OntgrendelFout, ontgrendel, tot_tijd
from api.services.agent_token import geef_uit
from api.views.agent_base import HeeftAgentScope
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

ONTGRENDEL = "/api/v1/agent/ontgrendel/"
AMS = ZoneInfo("Europe/Amsterdam")


def _code(device: TOTPDevice) -> str:
    return str(totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)).zfill(
        device.digits
    )


class TotTijdTests(MadeFlowTestCase):
    def test_overdag_geldt_tot_04_00_de_volgende_ochtend(self) -> None:
        nu = datetime(2026, 11, 22, 9, 41, tzinfo=AMS)
        self.assertEqual(timezone.localtime(tot_tijd(nu)), datetime(2026, 11, 23, 4, 0, tzinfo=AMS))

    def test_na_middernacht_geldt_tot_04_00_dezelfde_nacht(self) -> None:
        nu = datetime(2026, 11, 23, 1, 30, tzinfo=AMS)
        self.assertEqual(timezone.localtime(tot_tijd(nu)), datetime(2026, 11, 23, 4, 0, tzinfo=AMS))

    def test_hooguit_20_uur(self) -> None:
        nu = datetime(2026, 11, 22, 4, 30, tzinfo=AMS)
        self.assertEqual(tot_tijd(nu) - nu, timedelta(hours=20))


@override_settings(AGENT_API_ENABLED=True)
class AgentOntgrendelTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.user.email = "eigenaar@voorbeeld.test"
        self.user.save()
        self.device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        uitgifte = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude op laptop",
            scopes=[AgentScope.BEHEER.value],
            dagen=30,
        )
        self.token, self.geheim = uitgifte.token, uitgifte.geheim
        self.api = APIClient(HTTP_AUTHORIZATION=f"Agent {self.geheim}")
        mail.outbox.clear()

    def test_juiste_code_ontgrendelt_en_logt_zonder_de_code(self) -> None:
        code = _code(self.device)
        resp = self.api.post(ONTGRENDEL, {"code": code}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNotNone(agent_ontgrendel.actieve(self.token.pk))
        regels = AgentLogboek.objects.filter(tenant=self.tenant, tool="ontgrendel")
        self.assertEqual(regels.get().uitkomst, "gelukt")
        self.assertNotIn(code, str(list(AgentLogboek.objects.values())))

    def test_eerste_ontgrendeling_geeft_alarm_nieuw_adres_tweede_niet(self) -> None:
        ontgrendel(self.token, _code(self.device), "203.0.113.5")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("nieuw adres", mail.outbox[0].subject)
        TOTPDevice.objects.filter(pk=self.device.pk).update(last_t=-1)
        self.device.refresh_from_db()
        mail.outbox.clear()
        ontgrendel(self.token, _code(self.device), "203.0.113.5")
        self.assertEqual(mail.outbox, [])

    def test_foute_code_geeft_403_en_logregel(self) -> None:
        resp = self.api.post(ONTGRENDEL, {"code": "000000"}, format="json")
        self.assertEqual(resp.status_code, 403)
        self.assertIsNone(agent_ontgrendel.actieve(self.token.pk))
        self.assertEqual(
            AgentLogboek.objects.get(tenant=self.tenant, tool="ontgrendel").uitkomst, "geweigerd"
        )

    def test_onzin_code_geeft_400(self) -> None:
        resp = self.api.post(ONTGRENDEL, {"code": "12ab"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_na_drie_foute_codes_pauze_en_alarm_en_niet_meer_langs_het_device(self) -> None:
        # Koude blik 22 nov 2026: elke foute code verhoogt de login-throttle van de eigenaar.
        statussen = [
            self.api.post(ONTGRENDEL, {"code": "000000"}, format="json").status_code
            for _ in range(6)
        ]
        self.assertEqual(statussen[:3], [403, 403, 403])
        self.assertNotIn(200, statussen)
        self.token.refresh_from_db()
        self.assertIsNotNone(self.token.gepauzeerd_op)
        self.device.refresh_from_db()
        self.assertLessEqual(self.device.throttling_failure_count, agent_ontgrendel.MAX_MISLUKT)
        self.assertTrue(any("foute ontgrendelcodes" in m.subject for m in mail.outbox))

    def test_klanttekst_gelezen_op_slot_zet_de_rem_bij_ontgrendelen(self) -> None:
        agent_ontgrendel.onthoud_klanttekst(self.token.pk)

        ontgrendeling = ontgrendel(self.token, _code(self.device), None)

        self.assertTrue(agent_actie.rem_actief(ontgrendeling))

    def test_code_van_een_andere_eigenaar_werkt_niet(self) -> None:
        ander = User.objects.create_user(username="andere-eigenaar")
        TenantStaff.objects.create(
            user=ander, tenant=self.tenant, role=TenantStaff.ROLE_OWNER, is_active=True
        )
        ander_device = TOTPDevice.objects.create(user=ander, name="default", confirmed=True)
        with self.assertRaises(OntgrendelFout):
            ontgrendel(self.token, _code(ander_device), None)

    def test_maker_geen_eigenaar_meer_kan_niet_ontgrendelen(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_EMPLOYEE
        )
        with self.assertRaises(OntgrendelFout):
            ontgrendel(self.token, _code(self.device), None)

    def test_sleutel_zonder_beheer_kan_niet_ontgrendelen(self) -> None:
        smal = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Smal",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        ).token
        with self.assertRaises(OntgrendelFout):
            ontgrendel(smal, _code(self.device), None)

    def test_gepauzeerde_sleutel_komt_er_niet_in(self) -> None:
        self.token.gepauzeerd_op = timezone.now()
        self.token.save()
        resp = self.api.post(ONTGRENDEL, {"code": _code(self.device)}, format="json")
        self.assertEqual(resp.status_code, 401)

    def test_beheer_view_zonder_ontgrendeling_geweigerd_en_met_toegestaan(self) -> None:
        recht = HeeftAgentScope()
        principal = AgentPrincipal(
            token_id=self.token.pk,
            tenant_id=self.tenant.pk,
            scopes=(AgentScope.BEHEER.value,),
            label="x",
        )
        request = SimpleNamespace(user=principal, tenant=self.tenant)
        view = SimpleNamespace(agent_scope=AgentScope.BEHEER)
        self.assertFalse(recht.has_permission(request, view))
        self.assertIn("op slot", recht.message)
        AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=self.token,
            van=timezone.now() - timedelta(minutes=1),
            tot=timezone.now() + timedelta(hours=1),
        )
        self.assertTrue(HeeftAgentScope().has_permission(request, view))

    def test_verlopen_ontgrendeling_telt_niet(self) -> None:
        AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=self.token,
            van=timezone.now() - timedelta(hours=21),
            tot=timezone.now() - timedelta(hours=1),
        )
        self.assertIsNone(agent_ontgrendel.actieve(self.token.pk))

    def test_markeer_klanttekst_op_slot_onthoudt_het_lezen(self) -> None:
        agent_actie.markeer_klanttekst(self.token.pk)

        ontgrendeling = ontgrendel(self.token, _code(self.device), None)

        self.assertIsNotNone(ontgrendeling.klanttekst_gelezen_op)
