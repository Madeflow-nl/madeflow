"""Modelregels van AgentToken (ADR-0018 Regel 4)."""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from api.models import AgentScope, AgentToken
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase


class AgentTokenModelTests(FrozenTimeMixin, MadeFlowTestCase):
    def _token(self, **kwargs: object) -> AgentToken:
        velden: dict[str, object] = {
            "tenant": self.tenant,
            "uitgegeven_door": self.user,
            "label": "Claude op laptop",
            "token_hash": "a" * 64,
            "prefix": "mfa_abcd",
            "scopes": [AgentScope.BESTELLINGEN_LEZEN],
            "verloopt_op": timezone.now() + timedelta(days=30),
        }
        velden.update(kwargs)
        return AgentToken(**velden)

    def test_geldige_sleutel_slaagt_voor_full_clean(self) -> None:
        self._token().full_clean()

    def test_onbekend_recht_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._token(scopes=["admin"]).full_clean()

    def test_zonder_rechten_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._token(scopes=[]).full_clean()

    def test_overrulen_zonder_regels_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._token(scopes=[AgentScope.CAPACITEIT_OVERRULEN]).full_clean()

    def test_verloop_langer_dan_90_dagen_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._token(verloopt_op=timezone.now() + timedelta(days=91)).full_clean()

    def test_verloop_in_het_verleden_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._token(verloopt_op=timezone.now() - timedelta(minutes=1)).full_clean()

    def test_ingetrokken_of_verlopen_is_niet_bruikbaar(self) -> None:
        nu = timezone.now()
        self.assertTrue(self._token().is_bruikbaar(nu))
        self.assertFalse(self._token(revoked_at=nu).is_bruikbaar(nu))
        self.assertFalse(self._token(verloopt_op=nu).is_bruikbaar(nu))

    def test_label_uniek_zolang_actief_daarna_vrij(self) -> None:
        eerste = self._token()
        eerste.save()
        with transaction.atomic(), self.assertRaises(IntegrityError):
            self._token(token_hash="b" * 64).save()
        eerste.revoked_at = timezone.now()
        eerste.save()
        self._token(token_hash="c" * 64).save()

    def test_sleutel_is_alleen_zichtbaar_binnen_eigen_tenant(self) -> None:
        self._token().save()
        ander = Tenant.objects.create(
            name="Andere bakker", slug="andere-bakker", domain="ander.test"
        )
        self.assertEqual(AgentToken.objects.for_tenant(ander).count(), 0)
        self.assertEqual(AgentToken.objects.for_tenant(self.tenant).count(), 1)

    def test_agent_ingang_staat_standaard_uit(self) -> None:
        ander = Tenant.objects.create(
            name="Nieuwe bakker", slug="nieuwe-bakker", domain="nieuw.test"
        )
        self.assertFalse(ander.agent_api_actief)
