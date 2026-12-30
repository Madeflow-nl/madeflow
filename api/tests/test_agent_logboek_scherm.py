"""Het logboekscherm in de backoffice: bakkerstaal, ketenstatus en Zet terug (ADR-0019)."""

from __future__ import annotations

from api.tests.test_services_agent_terugzetten import STAAT, URL, AgentTerugzettenTests


class AgentLogboekSchermTests(AgentTerugzettenTests):
    def test_scherm_toont_logboek_en_zet_terug_via_post(self) -> None:
        nr = self._actie(22)
        resp = self.client.get(f"{URL}?agent_log=1")
        self.assertContains(resp, "Rozijnenbrood: zout 18 g wordt 22 g")
        self.assertContains(resp, "Logboek ongeschonden")
        resp = self.client.post(URL, {"agent_terugzetten": nr})
        self.assertRedirects(resp, f"{URL}?agent_log=1", fetch_redirect_response=False)
        self.assertEqual(STAAT["zout"], 18)

    def test_sleutelkaart_toont_ontgrendelstatus(self) -> None:
        resp = self.client.get(URL)
        self.assertContains(resp, "Ontgrendeld tot")
        self.assertContains(resp, "Alles behalve de rode lijst")
