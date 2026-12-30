"""Tests voor de sleutels en de aanmelding van een printbrug (PLAN_BONPRINTERS C5a, ADR-0024)."""

from __future__ import annotations

from typing import cast

from django.core.handlers.wsgi import WSGIRequest
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from api.authentication.printbrug import (
    AUTHENTICATION_FAILED,
    PrintBrugAuthentication,
    PrintBrugPrincipal,
)
from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from kassa.models_bonprinter import PrintBrug
from kassa.services.printbrug import (
    actieve_printbrug,
    hash_brugsleutel,
    is_geldige_vorm,
    maak_printbrug,
    trek_printbrug_in,
)


class PrintBrugSleutelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.uit = maak_printbrug(tenant=self.tenant, naam=" Balie 1 ", actor=self.user)

    def test_aanmaken_bewaart_alleen_de_hash_en_logt_zonder_sleutel(self) -> None:
        brug = self.uit.brug
        self.assertEqual(brug.naam, "Balie 1")
        self.assertTrue(is_geldige_vorm(self.uit.raw_secret))
        self.assertEqual(brug.token_hash, hash_brugsleutel(self.uit.raw_secret))
        self.assertNotIn(self.uit.raw_secret, repr(self.uit))
        log = ActivityLog.objects.get(tenant=self.tenant, action="printbrug_aangemaakt")
        self.assertNotIn(self.uit.raw_secret, f"{log.target_label}{log.changes}")

    def test_naam_verplicht_en_uniek_onder_actieve(self) -> None:
        with self.assertRaises(ValueError):
            maak_printbrug(tenant=self.tenant, naam="  ", actor=self.user)
        with self.assertRaises(ValueError):
            maak_printbrug(tenant=self.tenant, naam="Balie 1", actor=self.user)
        maak_printbrug(tenant=self.other_tenant, naam="Balie 1", actor=self.other_user)

    def test_actieve_brug_alleen_binnen_eigen_tenant(self) -> None:
        self.assertEqual(
            actieve_printbrug(tenant=self.tenant, raw_secret=self.uit.raw_secret), self.uit.brug
        )
        self.assertIsNone(
            actieve_printbrug(tenant=self.other_tenant, raw_secret=self.uit.raw_secret)
        )
        self.assertIsNone(actieve_printbrug(tenant=None, raw_secret=self.uit.raw_secret))

    def test_misvormde_sleutel_kost_geen_query(self) -> None:
        with self.assertNumQueries(0):
            self.assertIsNone(actieve_printbrug(tenant=self.tenant, raw_secret="pbr_kort"))

    def test_intrekken_maakt_de_sleutel_onbruikbaar_en_naam_weer_vrij(self) -> None:
        self.assertTrue(
            trek_printbrug_in(tenant=self.tenant, brug_id=self.uit.brug.pk, actor=self.user)
        )
        self.assertFalse(
            trek_printbrug_in(tenant=self.tenant, brug_id=self.uit.brug.pk, actor=self.user)
        )
        self.assertIsNone(actieve_printbrug(tenant=self.tenant, raw_secret=self.uit.raw_secret))
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="printbrug_ingetrokken").exists()
        )
        maak_printbrug(tenant=self.tenant, naam="Balie 1", actor=self.user)
        self.assertEqual(PrintBrug.objects.for_tenant(self.tenant).count(), 2)

    def test_intrekken_van_brug_van_andere_tenant_kan_niet(self) -> None:
        vreemd = maak_printbrug(tenant=self.other_tenant, naam="X", actor=self.other_user).brug
        self.assertFalse(trek_printbrug_in(tenant=self.tenant, brug_id=vreemd.pk, actor=self.user))


class PrintBrugAuthenticationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.uit = maak_printbrug(tenant=self.tenant, naam="Balie 1", actor=self.user)
        self.auth = PrintBrugAuthentication()

    def _request(self, header: str | None, tenant: object = None) -> WSGIRequest:
        extra = {"HTTP_AUTHORIZATION": header} if header is not None else {}
        request = cast(
            WSGIRequest, APIRequestFactory().get("/api/v1/printbrug/opdrachten/", **extra)
        )
        request.tenant = tenant if tenant is not None else self.tenant  # type: ignore[attr-defined]
        return request

    def test_geldige_sleutel_geeft_principal(self) -> None:
        principal, _ = self.auth.authenticate(self._request(f"PrintBrug {self.uit.raw_secret}"))
        self.assertIsInstance(principal, PrintBrugPrincipal)
        self.assertEqual(
            (principal.brug_id, principal.tenant_id), (self.uit.brug.pk, self.tenant.pk)
        )
        self.assertNotIn(self.uit.raw_secret, str(principal))

    def test_elk_foutpad_geeft_dezelfde_401(self) -> None:
        for header, tenant in [
            (None, None),
            ("PrintBrug", None),
            (f"Bearer {self.uit.raw_secret}", None),
            (f"PrintBrug {self.uit.raw_secret} extra", None),
            ("PrintBrug pbr_" + "Z" * 43, None),
            (f"PrintBrug {self.uit.raw_secret}", self.other_tenant),
        ]:
            with self.assertRaises(AuthenticationFailed) as fout:
                self.auth.authenticate(self._request(header, tenant))
            self.assertEqual(str(fout.exception.detail), AUTHENTICATION_FAILED)

    def test_header_noemt_het_schema(self) -> None:
        self.assertEqual(self.auth.authenticate_header(self._request(None)), "PrintBrug")
