"""Tests voor het opschonen_held_carts-command (nachtelijke opruiming oude tafels).

Deterministisch via FrozenTimeMixin (vaste woensdag), geen live klok: een kladje
van gisteren wordt verwijderd, dat van vandaag blijft; --dry-run verwijdert niets;
de opruiming loopt over alle (niet-demo) tenants.
"""

from __future__ import annotations

from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from kassa.models import HeldCart

_LINES = [{"productId": 1, "productName": "Volkoren", "qty": 1, "unitPrice": 3.5}]


class OpschonenHeldCartsTests(FrozenTimeMixin, TwoTenantTestCase):
    def _kladje(self, tenant: Tenant, user: User, days_ago: int = 0) -> HeldCart:
        kladje = HeldCart.objects.create(tenant=tenant, cashier=user, label="Tafel", lines=_LINES)
        if days_ago:
            # auto_now_add omzeilen: zet created_at expliciet via update.
            HeldCart.objects.filter(pk=kladje.pk).update(created_at=self._fixed_now_minus(days_ago))
        return kladje

    def test_oude_tafel_weg_vandaag_blijft(self) -> None:
        oud = self._kladje(self.tenant, self.user, days_ago=1)
        vandaag = self._kladje(self.tenant, self.user, days_ago=0)

        call_command("opschonen_held_carts", stdout=StringIO())

        self.assertFalse(HeldCart.objects.filter(pk=oud.pk).exists())
        self.assertTrue(HeldCart.objects.filter(pk=vandaag.pk).exists())

    def test_dry_run_verwijdert_niets(self) -> None:
        oud = self._kladje(self.tenant, self.user, days_ago=2)

        call_command("opschonen_held_carts", "--dry-run", stdout=StringIO())

        self.assertTrue(HeldCart.objects.filter(pk=oud.pk).exists())

    def test_alle_tenants_opgeschoond(self) -> None:
        eigen = self._kladje(self.tenant, self.user, days_ago=1)
        ander = self._kladje(self.other_tenant, self.other_user, days_ago=1)

        call_command("opschonen_held_carts", stdout=StringIO())

        self.assertFalse(HeldCart.objects.filter(pk=eigen.pk).exists())
        self.assertFalse(HeldCart.objects.filter(pk=ander.pk).exists())
