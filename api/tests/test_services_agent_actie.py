"""agent_actie: rode lijst, ontgrendeling, klanttekst-rem, voorstellen en logboek (ADR-0019)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core import mail
from django.utils import timezone

from api.models import AgentBeheerVoorstel, AgentLogboek, AgentOntgrendeling, AgentScope
from api.services import agent_actie
from api.services.agent_actie import ActieFout, Handler, Kleur, Voorbereid
from api.services.agent_token import geef_uit
from api.services.rode_lijst import RodeLijstFout
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

# Een nep-domein: een "recept" als dict, zodat de test los staat van echte domeinen.
WINKEL: dict[str, int] = {}


def _bereid_zout(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    oud = WINKEL.get("zout", 18)
    nieuw = int(params["zout"])
    if params.get("kapot"):

        def uitvoer() -> None:
            WINKEL["zout"] = nieuw
            raise RuntimeError("domeinfout")

    else:

        def uitvoer() -> None:
            WINKEL["zout"] = nieuw

    return Voorbereid(
        object_type="recipes.Recipe",
        object_id="1",
        voor={"zout_g": oud},
        na={"zout_g": nieuw},
        uitvoer=uitvoer,
        zin=f"Rozijnenbrood: zout {oud} g wordt {nieuw} g",
    )


def _bereid_rood(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    return Voorbereid("core.TenantStaff", "1", {}, {"rol": "owner"}, lambda: None)


class AgentActieTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        WINKEL.clear()
        agent_actie.registreer("test_zout", Handler("recepten", Kleur.GROEN, _bereid_zout))
        agent_actie.registreer("test_prijs", Handler("producten", Kleur.ORANJE_PLUS, _bereid_zout))
        agent_actie.registreer("test_rood", Handler("beheer", Kleur.GROEN, _bereid_rood))
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.user.email = "eigenaar@voorbeeld.test"
        self.user.save()
        self.token = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BEHEER.value],
            dagen=30,
        ).token
        self.ontgrendeling = AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=self.token,
            van=timezone.now() - timedelta(minutes=1),
            tot=timezone.now() + timedelta(hours=2),
        )
        mail.outbox.clear()

    def tearDown(self) -> None:
        for tool in ("test_zout", "test_prijs", "test_rood"):
            agent_actie.REGISTER.pop(tool, None)
        super().tearDown()

    def test_groen_wordt_direct_uitgevoerd_met_voor_en_na_in_het_logboek(self) -> None:
        uit = agent_actie.voer_uit(self.token, "test_zout", {"zout": 22}, "203.0.113.1")
        self.assertTrue(uit["uitgevoerd"])
        self.assertEqual(WINKEL["zout"], 22)
        regel = AgentLogboek.objects.get(tenant=self.tenant, tool="test_zout")
        self.assertEqual(
            (regel.uitkomst, regel.voor, (regel.na or {})["zout_g"]), ("gelukt", {"zout_g": 18}, 22)
        )
        self.assertEqual(regel.ontgrendel_id, self.ontgrendeling.pk)

    def test_zonder_ontgrendeling_geweigerd(self) -> None:
        self.ontgrendeling.delete()
        with self.assertRaises(ActieFout) as ctx:
            agent_actie.voer_uit(self.token, "test_zout", {"zout": 22}, None)
        self.assertEqual(ctx.exception.status, 403)
        self.assertNotIn("zout", WINKEL)

    def test_rode_lijst_geweigerd_met_logregel_en_alarm(self) -> None:
        with self.assertRaises(RodeLijstFout):
            agent_actie.voer_uit(self.token, "test_rood", {}, None)
        self.assertTrue(
            AgentLogboek.objects.filter(tenant=self.tenant, uitkomst="rode_lijst").exists()
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("rode lijst", mail.outbox[0].subject)

    def test_oranje_plus_is_altijd_een_voorstel(self) -> None:
        uit = agent_actie.voer_uit(self.token, "test_prijs", {"zout": 30}, None)
        self.assertFalse(uit["uitgevoerd"])
        self.assertEqual(uit["reden"], "oranje_plus")
        self.assertNotIn("zout", WINKEL)
        agent_actie.voer_voorstel_uit(self.token, uit["voorstel_id"], None)
        self.assertEqual(WINKEL["zout"], 30)

    def test_klanttekst_rem_maakt_30_minuten_lang_een_voorstel(self) -> None:
        agent_actie.markeer_klanttekst(self.token.pk)
        self.ontgrendeling.refresh_from_db()
        self.assertTrue(agent_actie.rem_actief(self.ontgrendeling))
        uit = agent_actie.voer_uit(self.token, "test_zout", {"zout": 22}, None)
        self.assertEqual((uit["uitgevoerd"], uit["reden"]), (False, "klanttekst_rem"))
        AgentOntgrendeling.objects.filter(pk=self.ontgrendeling.pk).update(
            klanttekst_gelezen_op=timezone.now() - timedelta(minutes=31)
        )
        self.assertTrue(
            agent_actie.voer_uit(self.token, "test_zout", {"zout": 22}, None)["uitgevoerd"]
        )

    def test_voorstel_eenmalig_en_alleen_met_dezelfde_sleutel(self) -> None:
        vid = agent_actie.voer_uit(self.token, "test_prijs", {"zout": 30}, None)["voorstel_id"]
        ander = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Ander",
            scopes=[AgentScope.BEHEER.value],
            dagen=30,
        ).token
        with self.assertRaises(ActieFout) as ctx:
            agent_actie.voer_voorstel_uit(ander, vid, None)
        self.assertEqual(ctx.exception.status, 403)
        agent_actie.voer_voorstel_uit(self.token, vid, None)
        with self.assertRaises(ActieFout) as ctx:
            agent_actie.voer_voorstel_uit(self.token, vid, None)
        self.assertEqual(ctx.exception.status, 409)

    def test_voorstel_vervalt_na_wijziging_of_na_10_minuten(self) -> None:
        vid = agent_actie.voer_uit(self.token, "test_prijs", {"zout": 30}, None)["voorstel_id"]
        WINKEL["zout"] = 19  # een mens wijzigt intussen
        with self.assertRaises(ActieFout) as ctx:
            agent_actie.voer_voorstel_uit(self.token, vid, None)
        self.assertEqual(ctx.exception.status, 409)
        vid2 = agent_actie.voer_uit(self.token, "test_prijs", {"zout": 30}, None)["voorstel_id"]
        AgentBeheerVoorstel.objects.filter(pk=vid2).update(verloopt_op=timezone.now())
        with self.assertRaises(ActieFout) as ctx:
            agent_actie.voer_voorstel_uit(self.token, vid2, None)
        self.assertEqual(ctx.exception.status, 410)

    def test_fout_in_domein_geeft_logregel_fout_en_geen_gelukt(self) -> None:
        with self.assertRaises(RuntimeError):
            agent_actie.voer_uit(self.token, "test_zout", {"zout": 22, "kapot": True}, None)
        uitkomsten = list(
            AgentLogboek.objects.filter(tenant=self.tenant, tool="test_zout").values_list(
                "uitkomst", flat=True
            )
        )
        self.assertEqual(uitkomsten, ["fout"])

    def test_meer_dan_30_wijzigingen_per_uur_geeft_een_alarm(self) -> None:
        for i in range(31):
            agent_actie.voer_uit(self.token, "test_zout", {"zout": i}, None)
        self.assertEqual(sum("30 wijzigingen" in m.subject for m in mail.outbox), 1)

    def test_onbekende_tool(self) -> None:
        with self.assertRaises(ActieFout) as ctx:
            agent_actie.voer_uit(self.token, "bestaat_niet", {}, None)
        self.assertEqual(ctx.exception.status, 404)
