"""Inkoopsleutel: aparte scopes, hooguit 30 dagen, alleen een owner, eigen rem (ADR-0019 Regel 8)."""

from __future__ import annotations

from types import SimpleNamespace

from django.core.cache import cache

from api.authentication.agent_token import AgentPrincipal
from api.models import AgentScope, AgentToken
from api.services.agent_token import geef_uit
from api.views.agent_base import AgentInkoopSchrijfThrottle, AgentSchrijfThrottle, schrijfrem
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase

LEZEN = AgentScope.INKOOP_LEZEN.value
SCHRIJVEN = AgentScope.INKOOP_SCHRIJVEN.value


class InkoopSleutelUitgevenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )

    def _geef(self, scopes: list[str], dagen: int = 30) -> AgentToken:
        return geef_uit(
            tenant=self.tenant, door=self.user, label="Inkoop Mac", scopes=scopes, dagen=dagen
        ).token

    def test_inkoopsleutel_van_30_dagen_mag(self) -> None:
        token = self._geef([LEZEN, SCHRIJVEN])

        self.assertEqual(sorted(token.scopes), [LEZEN, SCHRIJVEN])

    def test_schrijven_zonder_lezen_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValueError, "samen met inkoop bekijken"):
            self._geef([SCHRIJVEN])

    def test_samen_met_beheer_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValueError, "aparte sleutel"):
            self._geef([LEZEN, SCHRIJVEN, AgentScope.BEHEER.value])

    def test_samen_met_bestellingen_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValueError, "aparte sleutel"):
            self._geef([LEZEN, AgentScope.BESTELLINGEN_LEZEN.value])

    def test_langer_dan_30_dagen_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValueError, "30 dagen"):
            self._geef([LEZEN, SCHRIJVEN], dagen=60)

    def test_bestellingensleutel_mag_nog_steeds_90_dagen(self) -> None:
        token = self._geef([AgentScope.BESTELLINGEN_LEZEN.value], dagen=90)

        self.assertEqual(token.scopes, [AgentScope.BESTELLINGEN_LEZEN.value])

    def test_medewerker_kan_geen_inkoopsleutel_uitgeven(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_BAKER
        )

        with self.assertRaises(PermissionError):
            self._geef([LEZEN, SCHRIJVEN])
        self.assertFalse(AgentToken.objects.exists())


def _verzoek(token_id: int) -> SimpleNamespace:
    principal = AgentPrincipal(token_id=token_id, tenant_id=1, scopes=(LEZEN, SCHRIJVEN), label="t")
    return SimpleNamespace(user=principal)


class InkoopRemTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_inkoop_schrijven_krijgt_de_eigen_rem(self) -> None:
        self.assertIsInstance(schrijfrem(SCHRIJVEN), AgentInkoopSchrijfThrottle)
        self.assertIsInstance(schrijfrem(AgentScope.BESTELLINGEN_REGELS), AgentSchrijfThrottle)
        self.assertIsInstance(schrijfrem(None), AgentSchrijfThrottle)

    def test_201e_schrijfactie_in_een_uur_wordt_geweigerd(self) -> None:
        request = _verzoek(4242)

        toegestaan = [AgentInkoopSchrijfThrottle().allow_request(request, None) for _ in range(200)]
        tweehonderdeerste = AgentInkoopSchrijfThrottle().allow_request(request, None)

        self.assertTrue(all(toegestaan))
        self.assertFalse(tweehonderdeerste)

    def test_rem_telt_per_sleutel(self) -> None:
        eerste, tweede = _verzoek(1), _verzoek(2)
        for _ in range(200):
            AgentInkoopSchrijfThrottle().allow_request(eerste, None)

        self.assertTrue(AgentInkoopSchrijfThrottle().allow_request(tweede, None))
