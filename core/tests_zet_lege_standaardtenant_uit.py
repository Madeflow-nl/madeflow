"""Tests voor zet_lege_standaardtenant_uit (eigen installatie, docs/features/zelf-installeren.md).

Bewust een kale ``TestCase``: de tenant ``default`` uit migratie 0002 moet hier leeg zijn,
terwijl ``MadeFlowTestCase`` daar juist een medewerker en klant aan hangt.
"""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from core.management.commands.zet_lege_standaardtenant_uit import STANDAARD_SLUG
from core.models import Tenant
from customers.models import Customer


class ZetLegeStandaardtenantUitTests(TestCase):
    def _draai(self) -> str:
        out = StringIO()
        call_command("zet_lege_standaardtenant_uit", stdout=out)
        return out.getvalue()

    def _standaard(self) -> Tenant:
        return Tenant.objects.get(slug=STANDAARD_SLUG)

    def test_leeg_en_eigen_bakkerij_aanwezig_gaat_uit(self) -> None:
        Tenant.objects.create(name="Bakkerij De Proef", slug="bakkerij-de-proef")
        self.assertIn("uitgezet", self._draai())
        self.assertFalse(self._standaard().is_active)
        # Tweede keer: niets meer te doen.
        self.assertIn("niets gewijzigd", self._draai())

    def test_zonder_andere_bakkerij_blijft_hij_aan(self) -> None:
        Tenant.objects.exclude(slug=STANDAARD_SLUG).update(is_active=False)
        self._draai()
        self.assertTrue(self._standaard().is_active)

    def test_in_gebruik_blijft_hij_aan(self) -> None:
        Tenant.objects.create(name="Bakkerij De Proef", slug="bakkerij-de-proef")
        Customer.objects.create(tenant=self._standaard(), name="Klant", email="k@example.com")
        self.assertIn("in gebruik", self._draai())
        self.assertTrue(self._standaard().is_active)
