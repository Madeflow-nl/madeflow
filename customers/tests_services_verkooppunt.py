"""Verkooppunt vastleggen: openbaar alleen met toestemming (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from datetime import date

from core.test_base import TwoTenantTestCase
from customers.models import Customer
from customers.services_verkooppunt import zet_verkooppunt


class ZetVerkooppuntTests(TwoTenantTestCase):
    def test_standaard_openbaar_en_te_verbergen(self) -> None:
        klant = Customer.objects.create(
            tenant=self.tenant, name="Mick", company_name="De Notenkraker"
        )
        punt = zet_verkooppunt(
            self.tenant, klant=klant, naam="De Notenkraker", plaats="Wolvega", soort="natuurwinkel"
        )
        self.assertTrue(punt.openbaar)
        self.assertIsNone(punt.toestemming_op)
        punt = zet_verkooppunt(
            self.tenant,
            klant=klant,
            naam="De Notenkraker",
            plaats="Wolvega",
            soort="natuurwinkel",
            openbaar=False,
            toestemming_op=date(2026, 11, 5),
        )
        self.assertFalse(punt.openbaar)
        self.assertEqual(klant.verkooppunt.pk, punt.pk)
